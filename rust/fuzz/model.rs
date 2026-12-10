use _native::broker::Broker;

struct Bar {
    open: f64,
    high: f64,
    low: f64,
    close: f64,
    commands: [u8; 2],
}

fn bars(bytes: &[u8]) -> Vec<Bar> {
    bytes
        .as_chunks::<6>()
        .0
        .iter()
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

#[track_caller]
fn assert_close(actual: f64, expected: f64) {
    assert!(actual.is_finite() && expected.is_finite());
    let tolerance = 1e-8 + 1e-12 * actual.abs().max(expected.abs());
    assert!(
        (actual - expected).abs() <= tolerance,
        "{actual} differs from {expected}"
    );
}

pub fn check(data: &[u8]) {
    let [settings, relative_fee, fixed_fee, input @ ..] = data else {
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
    let relative = f64::from(*relative_fee as i8) / 10_000.0;
    let fixed = f64::from(*fixed_fee % 8) / 4.0;
    let fee = |size: i64, price: f64| fixed + size.unsigned_abs() as f64 * price * relative;
    let mut broker = Broker::new(initial_cash, bars.len(), spread, fixed, relative);
    broker
        .set_prices(
            bars.iter().map(|bar| bar.open).collect(),
            bars.iter().map(|bar| bar.high).collect(),
            bars.iter().map(|bar| bar.low).collect(),
            bars.iter().map(|bar| bar.close).collect(),
        )
        .unwrap();

    let mut expected_active: Vec<(usize, i64, usize)> = Vec::new();
    let mut expected_closed = Vec::new();
    let mut next_trade_id = 0;
    let mut expected_sources = Vec::new();

    for (index, bar) in bars.iter().enumerate() {
        assert!(bar.low > 0.0 && bar.low <= bar.open.min(bar.close));
        assert!(bar.high >= bar.open.max(bar.close));
        let size: i64 = expected_active.iter().map(|&(_, size, _)| size).sum();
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
        let pick = usize::from(bar.commands[1]);
        let mut closes = Vec::new();
        let mut markets = Vec::new();
        match bar.commands[0] % 8 {
            0 => {}
            1 => {
                markets.push(direction * units(bar.commands[0]));
                markets.push(direction * units(bar.commands[1]));
            }
            2 => closes.extend(expected_active.iter().map(|&(id, _, _)| id)),
            3 => {
                let order = -direction * (size.abs() + i64::from(bar.commands[1] % 17));
                if order != 0 {
                    markets.push(order);
                }
            }
            4 if !expected_active.is_empty() => {
                let count = 1 + pick % expected_active.len();
                markets.push(
                    -expected_active[..count]
                        .iter()
                        .map(|&(_, size, _)| size)
                        .sum::<i64>(),
                );
            }
            5 | 6 if !expected_active.is_empty() => {
                let id = expected_active[pick % expected_active.len()].0;
                closes.push(id);
                if bar.commands[0] % 8 == 6 {
                    closes.push(id);
                }
                // Without priority, this order also offsets the explicitly
                // closed trade before its close instruction can be processed.
                markets.push(-size);
            }
            _ => markets.push(direction * units(bar.commands[0])),
        }

        let mut expected_queue = Vec::new();
        for &market in &markets {
            expected_queue.push(
                broker
                    .submit_order(market as f64, None, None, None, None)
                    .unwrap(),
            );
        }
        for &id in &closes {
            broker.submit_close(id, 1.0).unwrap();
        }
        let before = broker.pending_orders();
        assert_eq!(
            before.len(),
            markets.len() + closes.len(),
            "pending count on bar {index}"
        );
        let actual_queue: Vec<_> = before
            .into_iter()
            .map(|id| broker.order(id).unwrap().1)
            .collect();
        let expected_parents: Vec<_> = closes
            .iter()
            .rev()
            .copied()
            .map(Some)
            .chain(markets.iter().map(|_| None))
            .collect();
        assert_eq!(
            actual_queue, expected_parents,
            "parent priority on bar {index}"
        );
        let actual_markets: Vec<_> = broker
            .pending_orders()
            .into_iter()
            .skip(closes.len())
            .collect();
        assert_eq!(
            actual_markets, expected_queue,
            "market order sequence on bar {index}"
        );

        // Independent position model: explicit closes run in reverse
        // submission order, then each market order offsets the oldest trades.
        for id in closes.into_iter().rev() {
            if let Some(offset) = expected_active
                .iter()
                .position(|&(trade, _, _)| trade == id)
            {
                expected_active.remove(offset);
                expected_closed.push((id, index));
            }
        }
        for (mut remaining, order_id) in markets.into_iter().zip(expected_queue) {
            while let Some(&(id, size, _)) = expected_active.first() {
                if remaining == 0 || size.signum() == remaining.signum() {
                    break;
                }
                assert!(
                    remaining.abs() >= size.abs(),
                    "generator requested a partial close"
                );
                remaining += size;
                expected_active.remove(0);
                expected_closed.push((id, index));
            }
            if remaining != 0 {
                expected_active.push((next_trade_id, remaining, index));
                expected_sources.push(order_id);
                next_trade_id += 1;
            }
        }
        let mut step = broker.begin_step(index).unwrap();
        assert_eq!(broker.advance(&mut step).unwrap(), None);
        assert!(broker.pending_orders().is_empty());
        assert!(
            broker
                .active_trades()
                .into_iter()
                .eq(expected_active.iter().map(|&(id, _, _)| id)),
            "active trades on bar {index}"
        );
        assert!(
            broker
                .closed_trades()
                .into_iter()
                .eq(expected_closed.iter().map(|&(id, _)| id)),
            "closed FIFO order on bar {index}"
        );
        for &(id, size, entry) in &expected_active {
            let actual = broker.trade_source(id).unwrap();
            assert_eq!(
                (actual.0, actual.2, actual.3),
                (size, entry, expected_sources[id]),
                "active trade {id} size/entry/source on bar {index}"
            );
        }
        for &(id, exit) in &expected_closed {
            assert_eq!(
                broker.trade_exit(id).unwrap().1,
                Some(exit),
                "closed trade {id} exit bar on bar {index}"
            );
            assert_eq!(
                broker.trade_source(id).unwrap().3,
                expected_sources[id],
                "closed trade {id} source order on bar {index}"
            );
        }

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
            assert_eq!(
                *direction,
                units.signum(),
                "trade {id} direction on bar {index}"
            );
            assert_close(entry, expected_entry(units, entry_bar));
            assert_eq!(
                broker.trade_exit(id).unwrap(),
                (None, None, 0.0, 0),
                "active trade {id} exit state on bar {index}"
            );
            cash -= fee(units, entry);
            expected_size += i128::from(units);
            unrealized += units as f64 * (bar.close - entry);
        }
        for id in closed {
            let (units, entry, entry_bar, _) = broker.trade_source(id).unwrap();
            let (exit, exit_bar, total_fee, at_open) = broker.trade_exit(id).unwrap();
            let (exit, exit_bar) = (exit.unwrap(), exit_bar.unwrap());
            assert!(units != 0 && entry_bar <= exit_bar && exit_bar <= index);
            assert_close(entry, expected_entry(units, entry_bar));
            assert_eq!(at_open, 1);
            assert_eq!(
                exit, bars[exit_bar].open,
                "closed trade {id} exit price on bar {index}"
            );
            let expected_fee = fee(units, entry) + fee(units, exit);
            assert_close(total_fee, expected_fee);
            cash += units as f64 * (exit - entry) - expected_fee;
        }
        let equity = cash + unrealized;
        assert_eq!(
            expected_size,
            expected_active
                .iter()
                .map(|&(_, size, _)| i128::from(size))
                .sum::<i128>(),
            "independent position size on bar {index}"
        );
        assert_eq!(
            broker.position_size(),
            expected_size,
            "position size on bar {index}"
        );
        assert_close(broker.cash(), cash);
        assert_close(broker.equity(bar.close), equity);
        assert_close(broker.equity_curve()[index], equity);
    }
}
