//! Matching and accounting shared by the extension and the Rust fuzz target.

use std::collections::VecDeque;

pub type OrderId = usize;
pub type TradeId = usize;

#[derive(Debug)]
pub enum BrokerError {
    InvalidIndex(&'static str),
    InvalidValue(&'static str),
    Unsupported(&'static str),
    Assertion(String),
}

#[derive(Debug)]
pub struct Step {
    bar: Bar,
    index: usize,
    orders: std::vec::IntoIter<OrderId>,
    reprocess: bool,
}

#[derive(Clone, Copy, Default)]
struct OrderPrices {
    limit: Option<f64>,
    stop: Option<f64>,
    sl: Option<f64>,
    tp: Option<f64>,
}

#[derive(Clone, Copy)]
struct Order {
    size: i64,
    parent_trade: Option<TradeId>,
    prices: OrderPrices,
}

#[derive(Clone, Copy, Debug)]
struct Bar {
    open: f64,
    high: f64,
    low: f64,
    close: f64,
}

#[derive(Clone, Copy)]
struct Fill {
    price: f64,
    at_open: bool,
    stop: Option<f64>,
    limit: Option<f64>,
}

fn set_price(price: Option<f64>) -> Option<f64> {
    price.filter(|price| *price != 0.0)
}

impl Order {
    fn match_bar(&mut self, bar: Bar) -> Option<Fill> {
        let long = self.size > 0;
        let stop = set_price(self.prices.stop);
        let limit = set_price(self.prices.limit);
        if let Some(stop) = stop {
            if !(if long {
                bar.high >= stop
            } else {
                bar.low <= stop
            }) {
                return None;
            }
            self.prices.stop = None;
        }

        let (price, at_open) = if let Some(limit) = limit {
            let hit = if long {
                bar.low <= limit
            } else {
                bar.high >= limit
            };
            let before_stop = if long {
                limit <= stop.unwrap_or(f64::NEG_INFINITY)
            } else {
                limit >= stop.unwrap_or(f64::INFINITY)
            };
            if !hit || before_stop {
                return None;
            }
            let reference = stop.unwrap_or(bar.open);
            if (long && limit < reference) || (!long && limit > reference) {
                (limit, false)
            } else {
                (reference, stop.is_none())
            }
        } else if let Some(stop) = stop {
            if (long && stop > bar.open) || (!long && stop < bar.open) {
                (stop, false)
            } else {
                (bar.open, true)
            }
        } else {
            (bar.open, true)
        };
        Some(Fill {
            price,
            at_open,
            stop,
            limit,
        })
    }
}

struct Trade {
    size: i64,
    order_id: OrderId,
    entry_price: f64,
    entry_bar: usize,
    exit: Option<(f64, usize, bool)>,
    sl: Option<OrderId>,
    tp: Option<OrderId>,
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
    bars: Vec<Bar>,
    equity_curve: Vec<f64>,
    orders: Vec<Order>,
    pending: VecDeque<OrderId>,
    trades: Vec<Trade>,
    active: Vec<TradeId>,
    closed: Vec<TradeId>,
}

impl Broker {
    pub fn set_prices(
        &mut self,
        open: Vec<f64>,
        high: Vec<f64>,
        low: Vec<f64>,
        close: Vec<f64>,
    ) -> Result<(), BrokerError> {
        if [open.len(), high.len(), low.len(), close.len()]
            .iter()
            .any(|&len| len != self.equity_curve.len())
        {
            return Err(BrokerError::InvalidValue(
                "broker prices must match the number of bars",
            ));
        }
        self.bars = open
            .into_iter()
            .zip(high)
            .zip(low)
            .zip(close)
            .map(|(((open, high), low), close)| Bar {
                open,
                high,
                low,
                close,
            })
            .collect();
        Ok(())
    }

    pub fn submit_order(
        &mut self,
        size: i64,
        limit: Option<f64>,
        stop: Option<f64>,
        sl: Option<f64>,
        tp: Option<f64>,
    ) -> Result<OrderId, BrokerError> {
        if size == 0 || size.unsigned_abs() > (1 << 53) {
            return Err(BrokerError::InvalidValue("invalid order size"));
        }
        Ok(self.enqueue(
            Order {
                size,
                parent_trade: None,
                prices: OrderPrices {
                    limit,
                    stop,
                    sl,
                    tp,
                },
            },
            false,
        ))
    }

    pub fn submit_close(&mut self, trade_id: TradeId) -> Result<(), BrokerError> {
        let size = -self.get_trade(trade_id)?.size;
        self.enqueue(
            Order {
                size,
                parent_trade: Some(trade_id),
                prices: OrderPrices::default(),
            },
            true,
        );
        Ok(())
    }

    pub fn cancel(&mut self, id: OrderId) -> Result<(), BrokerError> {
        self.remove_pending(id)?;
        if let Some(trade_id) = self.orders[id].parent_trade {
            let trade = &mut self.trades[trade_id];
            if trade.sl == Some(id) {
                trade.sl = None;
            } else if trade.tp == Some(id) {
                trade.tp = None;
            }
        }
        Ok(())
    }

    pub fn set_contingent(
        &mut self,
        trade_id: TradeId,
        is_stop: bool,
        price: Option<f64>,
    ) -> Result<(), BrokerError> {
        let trade = self.get_trade(trade_id)?;
        if let Some(id) = if is_stop { trade.sl } else { trade.tp } {
            self.cancel(id)?;
        }
        if let Some(price) = set_price(price) {
            self.add_contingent(trade_id, is_stop, price)?;
        }
        Ok(())
    }

    pub fn trade_contingent(
        &self,
        id: TradeId,
    ) -> Result<(Option<OrderId>, Option<OrderId>), BrokerError> {
        let trade = self.get_trade(id)?;
        Ok((trade.sl, trade.tp))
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

    pub fn order_prices(
        &self,
        id: OrderId,
    ) -> Result<(Option<f64>, Option<f64>, Option<f64>, Option<f64>), BrokerError> {
        let p = self
            .orders
            .get(id)
            .ok_or_else(|| BrokerError::InvalidIndex("unknown order ID"))?
            .prices;
        Ok((p.limit, p.stop, p.sl, p.tp))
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
    ) -> Result<(Option<f64>, Option<usize>, f64, bool), BrokerError> {
        let trade = self.get_trade(id)?;
        let (price, bar, at_open) = trade
            .exit
            .map_or((None, None, false), |(price, bar, at_open)| {
                (Some(price), Some(bar), at_open)
            });
        Ok((price, bar, trade.commissions, at_open))
    }

    pub fn trade_pl(&self, id: TradeId, mark: f64) -> Result<f64, BrokerError> {
        let trade = self.get_trade(id)?;
        Ok(trade.gross_pl(trade.exit.map_or(mark, |(price, _, _)| price)) - trade.commissions)
    }

    pub fn trade_return(&self, id: TradeId, mark: f64) -> Result<f64, BrokerError> {
        let trade = self.get_trade(id)?;
        let price = trade.exit.map_or(mark, |(price, _, _)| price);
        let direction = (trade.size as f64).signum();
        Ok(direction * (price / trade.entry_price - 1.0)
            - trade.commissions / (trade.size.unsigned_abs() as f64 * trade.entry_price))
    }

    pub fn trade_value(&self, id: TradeId, mark: f64) -> Result<f64, BrokerError> {
        let trade = self.get_trade(id)?;
        Ok(trade.size.unsigned_abs() as f64 * trade.exit.map_or(mark, |(price, _, _)| price))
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

    pub fn begin_step(&self, index: usize) -> Result<Step, BrokerError> {
        let bar = *self
            .bars
            .get(index)
            .ok_or(BrokerError::InvalidIndex("broker bar index out of range"))?;
        if (bar.open <= 0.0 || bar.close <= 0.0)
            && (!self.pending.is_empty() || !self.active.is_empty())
        {
            return Err(BrokerError::Unsupported(
                "Rust broker requires positive prices for market trading",
            ));
        }
        Ok(Step {
            bar,
            index,
            orders: self.pending_orders().into_iter(),
            reprocess: false,
        })
    }

    /// Process orders until the bar is complete or a warning must be delivered.
    pub fn advance(&mut self, step: &mut Step) -> Result<Option<OrderId>, BrokerError> {
        loop {
            for id in step.orders.by_ref() {
                if self.process_order(id, step.bar, step.index, &mut step.reprocess)? {
                    return Ok(Some(id));
                }
            }
            if !step.reprocess {
                break;
            }
            step.orders = self.pending_orders().into_iter();
            step.reprocess = false;
        }
        let equity = self.equity(step.bar.close);
        if equity <= 0.0 {
            return Err(BrokerError::Unsupported(
                "Rust broker does not support bankruptcy",
            ));
        }
        self.equity_curve[step.index] = equity;
        Ok(None)
    }

    /// Remove a parent order once the caller delivered its warning successfully.
    pub fn finish_warned_order(&mut self, id: OrderId) -> Result<(), BrokerError> {
        self.remove_pending(id)
    }
}

impl Broker {
    fn enqueue(&mut self, order: Order, first: bool) -> OrderId {
        let id = self.orders.len();
        self.orders.push(order);
        if first {
            self.pending.push_front(id);
        } else {
            self.pending.push_back(id);
        }
        id
    }

    fn remove_pending(&mut self, id: OrderId) -> Result<(), BrokerError> {
        let index = self
            .pending
            .iter()
            .position(|&pending| pending == id)
            .ok_or_else(|| BrokerError::InvalidValue("list.remove(x): x not in list"))?;
        self.pending.remove(index);
        Ok(())
    }

    fn add_contingent(
        &mut self,
        trade_id: TradeId,
        is_stop: bool,
        price: f64,
    ) -> Result<(), BrokerError> {
        if !(0.0 < price && price.is_finite()) {
            return Err(BrokerError::Assertion(format!(
                "Make sure 0 < price < inf! price: {price}"
            )));
        }
        let prices = if is_stop {
            OrderPrices {
                stop: Some(price),
                ..OrderPrices::default()
            }
        } else {
            OrderPrices {
                limit: Some(price),
                ..OrderPrices::default()
            }
        };
        let id = self.enqueue(
            Order {
                size: -self.trades[trade_id].size,
                parent_trade: Some(trade_id),
                prices,
            },
            is_stop,
        );
        if is_stop {
            self.trades[trade_id].sl = Some(id);
        } else {
            self.trades[trade_id].tp = Some(id);
        }
        Ok(())
    }

    fn process_order(
        &mut self,
        id: OrderId,
        bar: Bar,
        index: usize,
        reprocess: &mut bool,
    ) -> Result<bool, BrokerError> {
        if !self.pending.contains(&id) {
            return Ok(false);
        }
        let Some(fill) = self.orders[id].match_bar(bar) else {
            return Ok(false);
        };
        let order = self.orders[id];
        if let Some(trade_id) = order.parent_trade {
            let trade = &self.trades[trade_id];
            let triggered_sl = trade.sl == Some(id);
            let contingent = triggered_sl || trade.tp == Some(id);
            if trade.exit.is_none() {
                self.close_trade(trade_id, fill.price, index, fill.at_open)?;
                if triggered_sl {
                    // Preserve the submitted SL in the closed-trade result and held proxies.
                    self.orders[id].prices.stop = fill.stop;
                }
            } else if contingent {
                return Err(BrokerError::Assertion(String::new()));
            }
            if !contingent {
                self.remove_pending(id)?;
            }
            return Ok(false);
        }

        if self.fill_order(id, fill.price, bar.close, index, fill.at_open)? {
            let sl = set_price(order.prices.sl);
            let tp = set_price(order.prices.tp);
            if sl.is_some() || tp.is_some() {
                let directional_touch = if order.size > 0 {
                    tp.is_some_and(|tp| tp <= bar.high) && sl.unwrap_or(f64::NEG_INFINITY) < bar.low
                } else {
                    tp.is_some_and(|tp| tp >= bar.low) && sl.unwrap_or(f64::INFINITY) > bar.high
                };
                if fill.limit.is_none() && (fill.stop.is_none() || directional_touch) {
                    *reprocess = true;
                } else if [sl, tp]
                    .into_iter()
                    .flatten()
                    .any(|p| bar.low <= p && p <= bar.high)
                {
                    // The Python warning precedes removal of the parent order.
                    return Ok(true);
                }
            }
        }
        self.remove_pending(id)?;
        Ok(false)
    }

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

    fn fill_order(
        &mut self,
        id: OrderId,
        price: f64,
        close: f64,
        bar: usize,
        at_open: bool,
    ) -> Result<bool, BrokerError> {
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
            self.close_trade(self.active[0], price, bar, at_open)?;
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
                sl: None,
                tp: None,
                commissions: 0.0,
            });
            self.active.push(trade_id);
            let prices = self.orders[id].prices;
            if let Some(tp) = set_price(prices.tp) {
                self.add_contingent(trade_id, false, tp)?;
            }
            if let Some(sl) = set_price(prices.sl) {
                self.add_contingent(trade_id, true, sl)?;
            }
        }
        Ok(remaining != 0)
    }

    fn close_trade(
        &mut self,
        id: TradeId,
        price: f64,
        bar: usize,
        at_open: bool,
    ) -> Result<(), BrokerError> {
        self.active.retain(|&active| active != id);
        let trade = &self.trades[id];
        for order in [trade.sl, trade.tp].into_iter().flatten() {
            self.remove_pending(order)?;
        }
        let trade = &self.trades[id];
        let exit_fee = self.commission(trade.size, price);
        let entry_fee = self.commission(trade.size, trade.entry_price);
        self.cash += trade.gross_pl(price) - exit_fee;

        let trade = &mut self.trades[id];
        trade.exit = Some((price, bar, at_open));
        trade.commissions = exit_fee + entry_fee;
        self.closed.push(id);
        Ok(())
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
            bars: Vec::new(),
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
