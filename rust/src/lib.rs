use std::collections::VecDeque;

use pyo3::exceptions::{PyIndexError, PyValueError};
use pyo3::prelude::*;

type OrderId = usize;
type TradeId = usize;

fn unsupported_feature(py: Python<'_>, message: &str) -> PyResult<()> {
    let exception = py
        .import("backtesting.backtesting")?
        .getattr("UnsupportedEngineFeatureError")?
        .call1((message,))?;
    Err(PyErr::from_value(exception))
}

struct Order {
    size: i64,
    parent_trade: Option<TradeId>,
}

struct Trade {
    size: i64,
    order_id: OrderId,
    entry_price: f64,
    entry_bar: usize,
    exit: Option<(f64, usize)>,
    commissions: f64,
}

impl Trade {
    fn gross_pl(&self, price: f64) -> f64 {
        self.size as f64 * (price - self.entry_price)
    }
}

#[pyclass(module = "backtesting._native")]
struct Broker {
    #[pyo3(get)]
    cash: f64,
    spread: f64,
    fixed_commission: f64,
    relative_commission: f64,
    open: Vec<f64>,
    close: Vec<f64>,
    #[pyo3(get)]
    equity_curve: Vec<f64>,
    orders: Vec<Order>,
    pending: VecDeque<OrderId>,
    trades: Vec<Trade>,
    active: Vec<TradeId>,
    closed: Vec<TradeId>,
}

#[pymethods]
impl Broker {
    fn set_prices(&mut self, open: Vec<f64>, close: Vec<f64>) -> PyResult<()> {
        if open.len() != self.equity_curve.len() || close.len() != open.len() {
            return Err(PyValueError::new_err(
                "broker prices must match the number of bars",
            ));
        }
        self.open = open;
        self.close = close;
        Ok(())
    }

    fn submit_order(&mut self, size: i64) -> PyResult<OrderId> {
        if size == 0 || size.unsigned_abs() > (1 << 53) {
            return Err(PyValueError::new_err("invalid market order size"));
        }
        let id = self.orders.len();
        self.orders.push(Order {
            size,
            parent_trade: None,
        });
        self.pending.push_back(id);
        Ok(id)
    }

    fn submit_close(&mut self, trade_id: TradeId) -> PyResult<()> {
        let size = -self.get_trade(trade_id)?.size;
        let id = self.orders.len();
        self.orders.push(Order {
            size,
            parent_trade: Some(trade_id),
        });
        self.pending.push_front(id);
        Ok(())
    }

    fn pending_orders(&self) -> Vec<OrderId> {
        self.pending.iter().copied().collect()
    }

    fn active_trades(&self) -> Vec<TradeId> {
        self.active.clone()
    }

    fn closed_trades(&self) -> Vec<TradeId> {
        self.closed.clone()
    }

    fn order(&self, id: OrderId) -> PyResult<(i64, Option<TradeId>)> {
        let order = self
            .orders
            .get(id)
            .ok_or_else(|| PyIndexError::new_err("unknown order ID"))?;
        Ok((order.size, order.parent_trade))
    }

    fn trade_source(&self, id: TradeId) -> PyResult<(i64, f64, usize, OrderId)> {
        let trade = self.get_trade(id)?;
        Ok((
            trade.size,
            trade.entry_price,
            trade.entry_bar,
            trade.order_id,
        ))
    }

    fn trade_exit(&self, id: TradeId) -> PyResult<(Option<f64>, Option<usize>, f64)> {
        let trade = self.get_trade(id)?;
        let (price, bar) = trade
            .exit
            .map_or((None, None), |(price, bar)| (Some(price), Some(bar)));
        Ok((price, bar, trade.commissions))
    }

    fn trade_pl(&self, id: TradeId, mark: f64) -> PyResult<f64> {
        let trade = self.get_trade(id)?;
        Ok(trade.gross_pl(trade.exit.map_or(mark, |(price, _)| price)) - trade.commissions)
    }

    fn trade_return(&self, id: TradeId, mark: f64) -> PyResult<f64> {
        let trade = self.get_trade(id)?;
        let price = trade.exit.map_or(mark, |(price, _)| price);
        let direction = (trade.size as f64).signum();
        Ok(direction * (price / trade.entry_price - 1.0)
            - trade.commissions / (trade.size.unsigned_abs() as f64 * trade.entry_price))
    }

    fn trade_value(&self, id: TradeId, mark: f64) -> PyResult<f64> {
        let trade = self.get_trade(id)?;
        Ok(trade.size.unsigned_abs() as f64 * trade.exit.map_or(mark, |(price, _)| price))
    }

    fn position_size(&self) -> i128 {
        self.active_trades_iter()
            .map(|trade| i128::from(trade.size))
            .sum()
    }

    fn position_initial_value(&self) -> f64 {
        self.active_trades_iter().fold(0.0, |total, trade| {
            total + trade.size.unsigned_abs() as f64 * trade.entry_price
        })
    }

    fn position_pl(&self, close: f64) -> f64 {
        let entry_value = self.active_trades_iter().fold(0.0, |total, trade| {
            total + trade.size as f64 * trade.entry_price
        });
        close * self.position_size() as f64 - entry_value
    }

    fn equity(&self, close: f64) -> f64 {
        self.cash + self.position_pl(close)
    }

    fn step(&mut self, py: Python<'_>, bar: usize) -> PyResult<()> {
        let (&price, &close) = self
            .open
            .get(bar)
            .zip(self.close.get(bar))
            .ok_or_else(|| PyIndexError::new_err("broker bar index out of range"))?;
        if (price <= 0.0 || close <= 0.0) && (!self.pending.is_empty() || !self.active.is_empty()) {
            return unsupported_feature(
                py,
                "Rust broker requires positive prices for market trading",
            );
        }
        while let Some(&id) = self.pending.front() {
            let order = &self.orders[id];
            if let Some(trade_id) = order.parent_trade {
                if self.trades[trade_id].exit.is_none() {
                    self.close_trade(trade_id, price, bar);
                }
            } else {
                self.fill_market_order(py, id, price, close, bar)?;
            }
            self.pending.pop_front();
        }

        let equity = self.equity(close);
        if equity <= 0.0 {
            return unsupported_feature(py, "Rust broker does not support bankruptcy");
        }
        self.equity_curve[bar] = equity;
        Ok(())
    }
}

impl Broker {
    fn get_trade(&self, id: TradeId) -> PyResult<&Trade> {
        self.trades
            .get(id)
            .ok_or_else(|| PyIndexError::new_err("unknown trade ID"))
    }

    fn active_trades_iter(&self) -> impl Iterator<Item = &Trade> {
        self.active.iter().map(|&id| &self.trades[id])
    }

    fn commission(&self, size: i64, price: f64) -> f64 {
        self.fixed_commission + size.unsigned_abs() as f64 * price * self.relative_commission
    }

    fn fill_market_order(
        &mut self,
        py: Python<'_>,
        id: OrderId,
        price: f64,
        close: f64,
        bar: usize,
    ) -> PyResult<()> {
        let size = self.orders[id].size;
        let adjusted = price * (1.0 + self.spread.copysign(size as f64));
        let unit_cost = adjusted + self.commission(size, price) / size.unsigned_abs() as f64;

        // All active trades point in one direction. Identify whole trades to offset before
        // changing the account, so an order requiring a partial close fails without fills.
        let mut remaining = size;
        let mut offset_count = 0;
        for trade in self.active_trades_iter() {
            if remaining == 0 || remaining.signum() == trade.size.signum() {
                break;
            }
            if remaining.unsigned_abs() < trade.size.unsigned_abs() {
                return unsupported_feature(py, "Rust broker does not support partial closes");
            }
            remaining += trade.size;
            offset_count += 1;
        }

        for _ in 0..offset_count {
            self.close_trade(self.active[0], price, bar);
        }

        if remaining != 0 {
            // The first batch only supports margin=1 and orders that pass its funding check.
            let margin_used = self.active_trades_iter().fold(0.0, |total, trade| {
                total + trade.size.unsigned_abs() as f64 * close
            });
            let margin_available = (self.equity(close) - margin_used).max(0.0);
            if remaining.unsigned_abs() as f64 * unit_cost > margin_available {
                return unsupported_feature(py, "Rust broker does not support insufficient margin");
            }

            self.cash -= self.commission(remaining, adjusted);
            let trade_id = self.trades.len();
            self.trades.push(Trade {
                size: remaining,
                order_id: id,
                entry_price: adjusted,
                entry_bar: bar,
                exit: None,
                commissions: 0.0,
            });
            self.active.push(trade_id);
        }
        Ok(())
    }

    fn close_trade(&mut self, id: TradeId, price: f64, bar: usize) {
        let trade = &self.trades[id];
        let exit_fee = self.commission(trade.size, price);
        let entry_fee = self.commission(trade.size, trade.entry_price);
        self.cash += trade.gross_pl(price) - exit_fee;

        let trade = &mut self.trades[id];
        trade.exit = Some((price, bar));
        trade.commissions = exit_fee + entry_fee;
        self.active.retain(|&active| active != id);
        self.closed.push(id);
    }
}

#[pyfunction]
fn create_broker(
    cash: f64,
    bars: usize,
    spread: f64,
    fixed_commission: f64,
    relative_commission: f64,
) -> Broker {
    Broker {
        cash,
        spread,
        fixed_commission,
        relative_commission,
        open: Vec::new(),
        close: Vec::new(),
        equity_curve: vec![f64::NAN; bars],
        orders: Vec::new(),
        pending: VecDeque::new(),
        trades: Vec::new(),
        active: Vec::new(),
        closed: Vec::new(),
    }
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Broker>()?;
    module.add_function(wrap_pyfunction!(create_broker, module)?)?;
    Ok(())
}
