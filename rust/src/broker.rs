//! Matching and accounting shared by the extension and the Rust fuzz target.

use std::collections::VecDeque;

pub type OrderId = usize;
pub type TradeId = usize;

#[derive(Debug, PartialEq, Eq)]
pub enum BrokerError {
    InvalidIndex(&'static str),
    InvalidValue(&'static str),
    Unsupported(&'static str),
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

pub struct Broker {
    cash: f64,
    spread: f64,
    fixed_commission: f64,
    relative_commission: f64,
    open: Vec<f64>,
    close: Vec<f64>,
    equity_curve: Vec<f64>,
    orders: Vec<Order>,
    pending: VecDeque<OrderId>,
    trades: Vec<Trade>,
    active: Vec<TradeId>,
    closed: Vec<TradeId>,
}

impl Broker {
    pub fn set_prices(&mut self, open: Vec<f64>, close: Vec<f64>) -> Result<(), BrokerError> {
        if open.len() != self.equity_curve.len() || close.len() != open.len() {
            return Err(BrokerError::InvalidValue(
                "broker prices must match the number of bars",
            ));
        }
        self.open = open;
        self.close = close;
        Ok(())
    }

    pub fn submit_order(&mut self, size: i64) -> Result<OrderId, BrokerError> {
        if size == 0 || size.unsigned_abs() > (1 << 53) {
            return Err(BrokerError::InvalidValue("invalid market order size"));
        }
        let id = self.orders.len();
        self.orders.push(Order {
            size,
            parent_trade: None,
        });
        self.pending.push_back(id);
        Ok(id)
    }

    pub fn submit_close(&mut self, trade_id: TradeId) -> Result<(), BrokerError> {
        let size = -self.get_trade(trade_id)?.size;
        let id = self.orders.len();
        self.orders.push(Order {
            size,
            parent_trade: Some(trade_id),
        });
        self.pending.push_front(id);
        Ok(())
    }

    pub fn pending_orders(&self) -> Vec<OrderId> {
        self.pending.iter().copied().collect()
    }

    pub fn active_trades(&self) -> Vec<TradeId> {
        self.active.clone()
    }

    pub fn closed_trades(&self) -> Vec<TradeId> {
        self.closed.clone()
    }

    pub fn order(&self, id: OrderId) -> Result<(i64, Option<TradeId>), BrokerError> {
        let order = self
            .orders
            .get(id)
            .ok_or_else(|| BrokerError::InvalidIndex("unknown order ID"))?;
        Ok((order.size, order.parent_trade))
    }

    pub fn trade_source(&self, id: TradeId) -> Result<(i64, f64, usize, OrderId), BrokerError> {
        let trade = self.get_trade(id)?;
        Ok((
            trade.size,
            trade.entry_price,
            trade.entry_bar,
            trade.order_id,
        ))
    }

    pub fn trade_exit(
        &self,
        id: TradeId,
    ) -> Result<(Option<f64>, Option<usize>, f64), BrokerError> {
        let trade = self.get_trade(id)?;
        let (price, bar) = trade
            .exit
            .map_or((None, None), |(price, bar)| (Some(price), Some(bar)));
        Ok((price, bar, trade.commissions))
    }

    pub fn trade_pl(&self, id: TradeId, mark: f64) -> Result<f64, BrokerError> {
        let trade = self.get_trade(id)?;
        Ok(trade.gross_pl(trade.exit.map_or(mark, |(price, _)| price)) - trade.commissions)
    }

    pub fn trade_return(&self, id: TradeId, mark: f64) -> Result<f64, BrokerError> {
        let trade = self.get_trade(id)?;
        let price = trade.exit.map_or(mark, |(price, _)| price);
        let direction = (trade.size as f64).signum();
        Ok(direction * (price / trade.entry_price - 1.0)
            - trade.commissions / (trade.size.unsigned_abs() as f64 * trade.entry_price))
    }

    pub fn trade_value(&self, id: TradeId, mark: f64) -> Result<f64, BrokerError> {
        let trade = self.get_trade(id)?;
        Ok(trade.size.unsigned_abs() as f64 * trade.exit.map_or(mark, |(price, _)| price))
    }

    pub fn position_size(&self) -> i128 {
        self.active_trades_iter()
            .map(|trade| i128::from(trade.size))
            .sum()
    }

    pub fn position_initial_value(&self) -> f64 {
        self.active_trades_iter().fold(0.0, |total, trade| {
            total + trade.size.unsigned_abs() as f64 * trade.entry_price
        })
    }

    pub fn position_pl(&self, close: f64) -> f64 {
        let entry_value = self.active_trades_iter().fold(0.0, |total, trade| {
            total + trade.size as f64 * trade.entry_price
        });
        close * self.position_size() as f64 - entry_value
    }

    pub fn equity(&self, close: f64) -> f64 {
        self.cash + self.position_pl(close)
    }

    pub fn step(&mut self, bar: usize) -> Result<(), BrokerError> {
        let (&price, &close) = self
            .open
            .get(bar)
            .zip(self.close.get(bar))
            .ok_or_else(|| BrokerError::InvalidIndex("broker bar index out of range"))?;
        if (price <= 0.0 || close <= 0.0) && (!self.pending.is_empty() || !self.active.is_empty()) {
            return Err(BrokerError::Unsupported(
                "Rust broker requires positive prices for market trading",
            ));
        }
        while let Some(&id) = self.pending.front() {
            let order = &self.orders[id];
            if let Some(trade_id) = order.parent_trade {
                if self.trades[trade_id].exit.is_none() {
                    self.close_trade(trade_id, price, bar);
                }
            } else {
                self.fill_market_order(id, price, close, bar)?;
            }
            self.pending.pop_front();
        }

        let equity = self.equity(close);
        if equity <= 0.0 {
            return Err(BrokerError::Unsupported(
                "Rust broker does not support bankruptcy",
            ));
        }
        self.equity_curve[bar] = equity;
        Ok(())
    }
}

impl Broker {
    fn get_trade(&self, id: TradeId) -> Result<&Trade, BrokerError> {
        self.trades
            .get(id)
            .ok_or_else(|| BrokerError::InvalidIndex("unknown trade ID"))
    }

    fn active_trades_iter(&self) -> impl Iterator<Item = &Trade> {
        self.active.iter().map(|&id| &self.trades[id])
    }

    fn commission(&self, size: i64, price: f64) -> f64 {
        self.fixed_commission + size.unsigned_abs() as f64 * price * self.relative_commission
    }

    fn fill_market_order(
        &mut self,
        id: OrderId,
        price: f64,
        close: f64,
        bar: usize,
    ) -> Result<(), BrokerError> {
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
                return Err(BrokerError::Unsupported(
                    "Rust broker does not support partial closes",
                ));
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
                return Err(BrokerError::Unsupported(
                    "Rust broker does not support insufficient margin",
                ));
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

impl Broker {
    pub fn new(
        cash: f64,
        bars: usize,
        spread: f64,
        fixed_commission: f64,
        relative_commission: f64,
    ) -> Self {
        Self {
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

    pub fn cash(&self) -> f64 {
        self.cash
    }

    pub fn equity_curve(&self) -> &[f64] {
        &self.equity_curve
    }
}
