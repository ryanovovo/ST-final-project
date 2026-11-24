#![no_main]

use _native::broker::Broker;
use libfuzzer_sys::fuzz_target;

struct Bar {
    open: f64,
    high: f64,
    low: f64,
    close: f64,
    commands: [u8; 2],
}

fn bars(bytes: &[u8]) -> Vec<Bar> {
    bytes
        .chunks_exact(6)
        .take(64)
        .map(|row| {
            let open = 32.0 + f64::from(row[0]) / 4.0;
            let close = 32.0 + f64::from(row[1]) / 4.0;
            Bar {
                open,
                high: open.max(close) + f64::from(row[2]) / 8.0,
                low: open.min(close) - f64::from(row[3]) / 8.0,
                close,
                commands: [row[4], row[5]],
            }
        })
        .collect()
}

fn assert_close(actual: f64, expected: f64) {
    assert!(actual.is_finite() && expected.is_finite());
    let tolerance = 1e-8 + 1e-12 * actual.abs().max(expected.abs());
    assert!(
        (actual - expected).abs() <= tolerance,
        "{actual} differs from {expected}"
    );
}

fuzz_target!(|data: &[u8]| {
    let [settings, fees, input @ ..] = data else {
        return;
    };
    let bars = bars(input);
    if bars.is_empty() {
        return;
    }

    // Bound trade exposure so every generated scenario is within batch one's
    // supported funding range. Independent same-direction submissions and
    // reversals are handled below without requiring partial FIFO closes.
    let initial_cash = 1_000_000.0;
    let spread = f64::from(*settings as i8) / 10_000.0;
    let relative = f64::from(*fees as i8) / 10_000.0;
    let fixed = f64::from(*fees >> 6) / 4.0;
    let fee = |size: i64, price: f64| fixed + size.unsigned_abs() as f64 * price * relative;
    let mut broker = Broker::new(initial_cash, bars.len(), spread, fixed, relative);
    broker
        .set_prices(
            bars.iter().map(|bar| bar.open).collect(),
            bars.iter().map(|bar| bar.close).collect(),
        )
        .unwrap();

    for (index, bar) in bars.iter().enumerate() {
        assert!(bar.low > 0.0 && bar.low <= bar.open.min(bar.close));
        assert!(bar.high >= bar.open.max(bar.close));
        let before = broker.active_trades();
        let size: i64 = before
            .iter()
            .map(|&id| broker.trade_source(id).unwrap().0)
            .sum();
        let direction = if size == 0 {
            if bar.commands[0] & 0x80 == 0 {
                1
            } else {
                -1
            }
        } else {
            size.signum()
        };
        let units = |command| 1 + i64::from(command >> 4);
        // Extra same-direction orders may share a bar. A reversal offsets
        // the entire starting position, and only runs on its own bar.
        let submitted_position = match bar.commands[0] % 4 {
            0 => size,
            1 => {
                let order = direction * units(bar.commands[0]);
                broker.submit_order(order).unwrap();
                let extra = if bar.commands[1] & 1 != 0 {
                    let order = direction * units(bar.commands[1]);
                    broker.submit_order(order).unwrap();
                    order
                } else {
                    0
                };
                size + order + extra
            }
            2 => {
                for &id in before.iter().rev() {
                    broker.submit_close(id).unwrap();
                }
                0
            }
            3 => {
                let remainder = i64::from(bar.commands[1] % 17);
                let order = -direction * (size.abs() + remainder);
                if order != 0 {
                    broker.submit_order(order).unwrap();
                }
                size + order
            }
            _ => unreachable!(),
        };
        broker.step(index).unwrap();
        assert!(broker.pending_orders().is_empty());

        // Derive the account independently from the broker's trade ledger,
        // rather than calling its P/L, equity, commission or position helpers.
        let expected_entry = |units: i64, entry_bar: usize| {
            let spread = if units < 0 {
                -spread.abs()
            } else {
                spread.abs()
            };
            bars[entry_bar].open * (1.0 + spread)
        };
        let active = broker.active_trades();
        let closed = broker.closed_trades();
        let mut trade_ids = active.clone();
        trade_ids.extend_from_slice(&closed);
        trade_ids.sort_unstable();
        assert!(trade_ids.iter().copied().eq(0..trade_ids.len()));

        let mut expected_size = 0_i128;
        let mut cash = initial_cash;
        let mut unrealized = 0.0;
        let mut position_direction = None;
        for id in active {
            let (units, entry, entry_bar, _) = broker.trade_source(id).unwrap();
            assert!(units != 0 && entry_bar <= index);
            let direction = position_direction.get_or_insert(units.signum());
            assert_eq!(*direction, units.signum());
            assert_close(entry, expected_entry(units, entry_bar));
            assert_eq!(broker.trade_exit(id).unwrap(), (None, None, 0.0));
            cash -= fee(units, entry);
            expected_size += i128::from(units);
            unrealized += units as f64 * (bar.close - entry);
        }
        for id in closed {
            let (units, entry, entry_bar, _) = broker.trade_source(id).unwrap();
            let (exit, exit_bar, total_fee) = broker.trade_exit(id).unwrap();
            let (exit, exit_bar) = (exit.unwrap(), exit_bar.unwrap());
            assert!(units != 0 && entry_bar <= exit_bar && exit_bar <= index);
            assert_close(entry, expected_entry(units, entry_bar));
            assert_eq!(exit, bars[exit_bar].open);
            let expected_fee = fee(units, entry) + fee(units, exit);
            assert_close(total_fee, expected_fee);
            cash += units as f64 * (exit - entry) - expected_fee;
        }
        let equity = cash + unrealized;
        assert_eq!(expected_size, i128::from(submitted_position));
        assert_eq!(broker.position_size(), expected_size);
        assert_close(broker.cash(), cash);
        assert_close(broker.equity(bar.close), equity);
        assert_close(broker.equity_curve()[index], equity);
    }
});
