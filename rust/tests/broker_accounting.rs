use _native::broker::{Broker, Warning};

#[path = "../fuzz/model.rs"]
mod model;

fn broker(cash: f64, spread: f64, fixed: f64, relative: f64) -> Broker {
    let mut broker = Broker::new(cash, 3, spread, fixed, relative);
    broker
        .set_prices(
            vec![100., 110., 120.],
            vec![100., 110., 120.],
            vec![100., 110., 120.],
            vec![100., 115., 120.],
        )
        .unwrap();
    broker
}

fn step(broker: &mut Broker, index: usize) {
    let mut step = broker.begin_step(index).unwrap();
    assert_eq!(broker.advance(&mut step).unwrap(), None);
}

#[test]
fn fixed_fuzz_inputs_replay_the_same_model() {
    for (name, bytes) in [
        (
            "fifo-reversal",
            include_bytes!("../fuzz/regressions/fifo-reversal").as_slice(),
        ),
        (
            "close-priority",
            include_bytes!("../fuzz/regressions/close-priority").as_slice(),
        ),
        (
            "duplicate-close",
            include_bytes!("../fuzz/regressions/duplicate-close").as_slice(),
        ),
        (
            "rebate-spread",
            include_bytes!("../fuzz/regressions/rebate-spread").as_slice(),
        ),
    ] {
        eprintln!("replaying {name}");
        model::check(bytes);
    }
}

#[test]
fn reversal_closes_oldest_trades_at_unadjusted_price() {
    let mut b = broker(10_000., 0.01, 0., 0.);
    b.submit_order(2.0, None, None, None, None).unwrap();
    b.submit_order(3.0, None, None, None, None).unwrap();
    step(&mut b, 0);
    let source = b.submit_order(-6.0, None, None, None, None).unwrap();
    step(&mut b, 1);
    assert_eq!(b.closed_trades(), vec![0, 1]);
    assert_eq!(b.active_trades(), vec![2]);
    assert_eq!(b.trade_source(2).unwrap(), (-1, 108.9, 1, source));
    assert_eq!(b.trade_exit(0).unwrap(), (Some(110.), Some(1), 0., 1));
    assert_eq!(b.trade_exit(1).unwrap(), (Some(110.), Some(1), 0., 1));
    assert!((b.cash() - 10_045.).abs() < 1e-10);
}

#[test]
fn close_orders_run_before_markets_and_duplicate_close_is_ignored() {
    let mut b = broker(10_000., 0., 0., 0.);
    b.submit_order(2.0, None, None, None, None).unwrap();
    b.submit_order(3.0, None, None, None, None).unwrap();
    step(&mut b, 0);
    let market = b.submit_order(-5.0, None, None, None, None).unwrap();
    b.submit_close(1, 1.0).unwrap();
    b.submit_close(0, 1.0).unwrap();
    b.submit_close(0, 1.0).unwrap();
    step(&mut b, 1);
    assert_eq!(b.closed_trades(), vec![0, 1]);
    assert_eq!(b.trade_source(2).unwrap(), (-5, 110., 1, market));
    assert!(b.pending_orders().is_empty());
}

#[test]
fn commissions_cash_and_equity_use_entry_and_exit_prices() {
    let mut b = broker(10_000., 0.01, 1., 0.001);
    b.submit_order(2.0, None, None, None, None).unwrap();
    step(&mut b, 0);
    assert!((b.cash() - 9_998.798).abs() < 1e-10);
    assert!((b.equity(100.) - 9_996.798).abs() < 1e-10);
    b.submit_close(0, 1.0).unwrap();
    step(&mut b, 1);
    // Entry 101, exit 110: gross 18; fees 1.202 + 1.22.
    assert!((b.trade_exit(0).unwrap().2 - 2.422).abs() < 1e-10);
    assert!((b.cash() - 10_015.578).abs() < 1e-10);
    assert_eq!(b.equity(115.), b.cash());
    assert_eq!(b.equity_curve()[1], b.cash());
}

#[test]
fn partial_fifo_close_preserves_remaining_trade_and_closes_a_copy() {
    let mut b = broker(10_000., 0., 0., 0.);
    b.submit_order(2.0, None, None, None, None).unwrap();
    let source = b.submit_order(3.0, None, None, None, None).unwrap();
    step(&mut b, 0);
    b.submit_order(-3.0, None, None, None, None).unwrap();
    step(&mut b, 1);
    assert_eq!(b.active_trades(), vec![1]);
    assert_eq!(b.closed_trades(), vec![0, 2]);
    assert_eq!(b.trade_source(1).unwrap(), (2, 100., 0, source));
    assert_eq!(b.trade_source(2).unwrap(), (1, 100., 0, source));
    assert_eq!(b.cash(), 10_030.);
    assert!(b.pending_orders().is_empty());
}

#[test]
fn insufficient_margin_can_follow_successful_fifo_offsets() {
    let mut b = broker(1_000., 0., 0., 0.);
    b.submit_order(2.0, None, None, None, None).unwrap();
    step(&mut b, 0);
    let pending = b.submit_order(-100.0, None, None, None, None).unwrap();
    let mut s = b.begin_step(1).unwrap();
    assert_eq!(
        b.advance(&mut s).unwrap(),
        Some((pending, Warning::OrderInsufficientMargin))
    );
    assert!(b.active_trades().is_empty());
    assert_eq!(b.closed_trades(), vec![0]);
    assert_eq!(b.cash(), 1_020.);
    assert_eq!(b.pending_orders(), vec![pending]);
    b.finish_warned_order(pending).unwrap();
    assert_eq!(b.advance(&mut s).unwrap(), None);
    assert!(b.pending_orders().is_empty());
}
