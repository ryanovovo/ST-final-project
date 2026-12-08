//! Matching and accounting shared by the extension and the Rust fuzz target.

use std::collections::VecDeque;

pub type OrderId = usize;
pub type TradeId = usize;

#[derive(Debug)]
pub enum BrokerError {
    OutOfMoney,
    InvalidIndex(&'static str),
    InvalidValue(&'static str),
    Unsupported(&'static str),
    Assertion(String),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Warning {
    Contingent,
    RelativeOrderInsufficientMargin,
    OrderInsufficientMargin,
}

enum FillOutcome {
    Opened,
    Closed,
    Rejected(Warning),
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
    size: f64,
    size_is_float: bool,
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
    // 0: computed Python float, 1: Open scalar, 2: Close scalar.
    price_source: u8,
    stop: Option<f64>,
    limit: Option<f64>,
}

fn set_price(price: Option<f64>) -> Option<f64> {
    price.filter(|price| *price != 0.0)
}

impl Order {
    fn match_bar(&mut self, bar: Bar) -> Option<Fill> {
        let long = self.size > 0.0;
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
            price_source: u8::from(at_open),
            stop,
            limit,
        })
    }
}

struct Trade {
    size: i64,
    size_is_float: bool,
    order_id: OrderId,
    entry_price: f64,
    entry_bar: usize,
    exit: Option<(f64, usize, u8)>,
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
    leverage: f64,
    hedging: bool,
    exclusive_orders: bool,
    trade_on_close: bool,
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
        size: f64,
        limit: Option<f64>,
        stop: Option<f64>,
        sl: Option<f64>,
        tp: Option<f64>,
    ) -> Result<OrderId, BrokerError> {
        if size == 0.0
            || !size.is_finite()
            || size.abs() > (1_u64 << 53) as f64
            || (size.abs() >= 1.0 && size.fract() != 0.0)
        {
            return Err(BrokerError::InvalidValue("invalid order size"));
        }
        if self.exclusive_orders {
            // Match Python's mutation during list iteration: cancellation can
            // skip the next pending order. This observable oracle quirk stays.
            let mut index = 0;
            while index < self.pending.len() {
                let id = self.pending[index];
                let contingent = self.orders[id].parent_trade.is_some_and(|trade| {
                    self.trades[trade].sl == Some(id) || self.trades[trade].tp == Some(id)
                });
                if !contingent {
                    self.cancel(id)?;
                }
                index += 1;
            }
            for trade in self.active.clone() {
                self.submit_close(trade, 1.0)?;
            }
        }
        Ok(self.enqueue(
            Order {
                size,
                size_is_float: true,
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

    pub fn submit_close(&mut self, trade_id: TradeId, portion: f64) -> Result<(), BrokerError> {
        let size = self.get_trade(trade_id)?.size as f64;
        let close_size = (size.abs() * portion)
            .round_ties_even()
            .max(1.0)
            .copysign(-size);
        self.enqueue(
            Order {
                size: close_size,
                size_is_float: true,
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

    pub fn order(&self, id: OrderId) -> Result<(f64, Option<TradeId>), BrokerError> {
        let order = self
            .orders
            .get(id)
            .ok_or_else(|| BrokerError::InvalidIndex("unknown order ID"))?;
        Ok((order.size, order.parent_trade))
    }

    pub fn order_size_is_float(&self, id: OrderId) -> Result<bool, BrokerError> {
        self.orders
            .get(id)
            .map(|order| order.size_is_float)
            .ok_or(BrokerError::InvalidIndex("unknown order ID"))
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

    pub fn trade_size_is_float(&self, id: TradeId) -> Result<bool, BrokerError> {
        Ok(self.get_trade(id)?.size_is_float)
    }

    pub fn trade_exit(
        &self,
        id: TradeId,
    ) -> Result<(Option<f64>, Option<usize>, f64, u8), BrokerError> {
        let trade = self.get_trade(id)?;
        let (price, bar, source) = trade.exit.map_or((None, None, 0), |(price, bar, source)| {
            (Some(price), Some(bar), source)
        });
        Ok((price, bar, trade.commissions, source))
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

    pub fn margin_available(&self, close: f64) -> f64 {
        let margin_used = self.active_trades_iter().fold(0.0, |total, trade| {
            total + trade.size.unsigned_abs() as f64 * close / self.leverage
        });
        (self.equity(close) - margin_used).max(0.0)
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
    pub fn advance(&mut self, step: &mut Step) -> Result<Option<(OrderId, Warning)>, BrokerError> {
        loop {
            for id in step.orders.by_ref() {
                if let Some(warning) =
                    self.process_order(id, step.bar, step.index, &mut step.reprocess)?
                {
                    return Ok(Some((id, warning)));
                }
            }
            if !step.reprocess {
                break;
            }
            step.orders = self.pending_orders().into_iter();
            step.reprocess = false;
        }
        let equity = self.equity(step.bar.close);
        self.equity_curve[step.index] = equity;
        if equity <= 0.0 {
            // Python removes from the list it is iterating, closing every
            // other trade. Preserve the remaining proxies and pending orders.
            let mut index = 0;
            while index < self.active.len() {
                self.close_trade(self.active[index], step.bar.close, step.index, 2)?;
                index += 1;
            }
            self.cash = 0.0;
            self.equity_curve[step.index..].fill(0.0);
            return Err(BrokerError::OutOfMoney);
        }
        Ok(None)
    }

    /// Remove the queued order once the caller delivered its warning successfully.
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
                size: -(self.trades[trade_id].size as f64),
                size_is_float: true,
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
    ) -> Result<Option<Warning>, BrokerError> {
        if !self.pending.contains(&id) {
            return Ok(None);
        }
        let Some(mut fill) = self.orders[id].match_bar(bar) else {
            return Ok(None);
        };
        let order = self.orders[id];
        let contingent = order.parent_trade.is_some_and(|trade| {
            self.trades[trade].sl == Some(id) || self.trades[trade].tp == Some(id)
        });
        let market = fill.limit.is_none() && fill.stop.is_none();
        let mut time_index = index;
        if self.trade_on_close && !contingent && fill.limit.is_none() {
            let previous = self.bars[index.saturating_sub(1)].close;
            fill.price = if let Some(stop) = fill.stop {
                if order.size > 0.0 {
                    previous.max(stop)
                } else {
                    previous.min(stop)
                }
            } else {
                previous
            };
            let uses_close = fill.stop.is_none_or(|stop| {
                if order.size > 0.0 {
                    previous >= stop
                } else {
                    previous <= stop
                }
            });
            fill.price_source = if uses_close { 2 } else { 0 };
            if market {
                time_index = index.saturating_sub(1);
            }
        }
        if let Some(trade_id) = order.parent_trade {
            let trade = &self.trades[trade_id];
            let triggered_sl = trade.sl == Some(id);
            let contingent = triggered_sl || trade.tp == Some(id);
            if trade.exit.is_none() {
                let close_units = trade.size.unsigned_abs().min(order.size.abs() as u64);
                let reduction = if order.size < 0.0 {
                    -(close_units as i64)
                } else {
                    close_units as i64
                };
                self.reduce_trade(trade_id, reduction, true, fill, time_index)?;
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
            return Ok(None);
        }

        let outcome = self.fill_order(id, fill, bar.close, time_index)?;
        if let FillOutcome::Rejected(warning) = outcome {
            return Ok(Some(warning));
        }
        if matches!(outcome, FillOutcome::Opened) {
            let sl = set_price(order.prices.sl);
            let tp = set_price(order.prices.tp);
            if sl.is_some() || tp.is_some() {
                let directional_touch = if order.size > 0.0 {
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
                    return Ok(Some(Warning::Contingent));
                }
            }
        }
        self.remove_pending(id)?;
        Ok(None)
    }

    fn get_trade(&self, id: TradeId) -> Result<&Trade, BrokerError> {
        self.trades
            .get(id)
            .ok_or_else(|| BrokerError::InvalidIndex("unknown trade ID"))
    }

    fn active_trades_iter(&self) -> impl Iterator<Item = &Trade> {
        self.active.iter().map(|&id| &self.trades[id])
    }

    fn commission(&self, size: f64, price: f64) -> f64 {
        self.fixed_commission + size.abs() * price * self.relative_commission
    }

    fn fill_order(
        &mut self,
        id: OrderId,
        fill: Fill,
        close: f64,
        bar: usize,
    ) -> Result<FillOutcome, BrokerError> {
        let size = self.orders[id].size;
        let adjusted = fill.price * (1.0 + self.spread.copysign(size));
        let unit_cost = adjusted + self.commission(size, fill.price) / size.abs();
        let mut remaining = if size.abs() < 1.0 {
            let budget = self.margin_available(close) * self.leverage * size.abs();
            // NumPy's floating floor division uses the remainder to select the
            // quotient. floor(budget / unit_cost) can round up at a boundary.
            let rem = budget % unit_cost;
            let mut div = (budget - rem) / unit_cost;
            if rem != 0.0 && rem.is_sign_negative() != unit_cost.is_sign_negative() {
                div -= 1.0;
            }
            let mut quotient = div.floor();
            if div - quotient > 0.5 {
                quotient += 1.0;
            }
            if !quotient.is_finite() || quotient.abs() > (1_u64 << 53) as f64 {
                return Err(BrokerError::Unsupported(
                    "relative order resolves outside the supported unit range",
                ));
            }
            if quotient == 0.0 {
                return Ok(FillOutcome::Rejected(
                    Warning::RelativeOrderInsufficientMargin,
                ));
            }
            quotient.copysign(size) as i64
        } else {
            size as i64
        };

        // All active trades point in one direction with hedging disabled.
        let mut remaining_is_float = false;
        let opposite = if self.hedging {
            Vec::new()
        } else {
            self.active.clone()
        };
        for trade_id in opposite {
            let trade = &self.trades[trade_id];
            let trade_size = trade.size;
            if remaining == 0 {
                break;
            }
            if remaining.signum() == trade_size.signum() {
                continue;
            }
            if remaining.unsigned_abs() < trade_size.unsigned_abs() {
                self.reduce_trade(trade_id, remaining, remaining_is_float, fill, bar)?;
                remaining = 0;
            } else {
                remaining_is_float |= trade.size_is_float;
                self.close_trade(trade_id, fill.price, bar, fill.price_source)?;
                remaining += trade_size;
            }
        }

        if remaining.unsigned_abs() as f64 * unit_cost
            > self.margin_available(close) * self.leverage
        {
            return Ok(FillOutcome::Rejected(Warning::OrderInsufficientMargin));
        }
        if remaining != 0 {
            self.cash -= self.commission(remaining as f64, adjusted);
            let trade_id = self.trades.len();
            self.trades.push(Trade {
                size: remaining,
                size_is_float: remaining_is_float,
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
            return Ok(FillOutcome::Opened);
        }
        Ok(FillOutcome::Closed)
    }

    fn reduce_trade(
        &mut self,
        id: TradeId,
        reduction: i64,
        reduction_is_float: bool,
        fill: Fill,
        bar: usize,
    ) -> Result<(), BrokerError> {
        let trade = &mut self.trades[id];
        let remaining = trade.size + reduction;
        if remaining == 0 {
            return self.close_trade(id, fill.price, bar, fill.price_source);
        }

        trade.size = remaining;
        trade.size_is_float |= reduction_is_float;
        for order in [trade.sl, trade.tp].into_iter().flatten() {
            self.orders[order].size = -(remaining as f64);
            self.orders[order].size_is_float = trade.size_is_float;
        }
        let closed = Trade {
            size: -reduction,
            size_is_float: reduction_is_float,
            order_id: trade.order_id,
            entry_price: trade.entry_price,
            entry_bar: trade.entry_bar,
            exit: None,
            sl: None,
            tp: None,
            commissions: 0.0,
        };
        let closed_id = self.trades.len();
        self.trades.push(closed);
        self.active.push(closed_id);
        self.close_trade(closed_id, fill.price, bar, fill.price_source)
    }

    fn close_trade(
        &mut self,
        id: TradeId,
        price: f64,
        bar: usize,
        price_source: u8,
    ) -> Result<(), BrokerError> {
        self.active.retain(|&active| active != id);
        let trade = &self.trades[id];
        for order in [trade.sl, trade.tp].into_iter().flatten() {
            self.remove_pending(order)?;
        }
        let trade = &self.trades[id];
        let exit_fee = self.commission(trade.size as f64, price);
        let entry_fee = self.commission(trade.size as f64, trade.entry_price);
        self.cash += trade.gross_pl(price) - exit_fee;

        let trade = &mut self.trades[id];
        trade.exit = Some((price, bar, price_source));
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
            leverage: 1.0,
            hedging: false,
            exclusive_orders: false,
            trade_on_close: false,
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

    pub fn configure(
        &mut self,
        margin: f64,
        hedging: bool,
        exclusive_orders: bool,
        trade_on_close: bool,
    ) {
        self.leverage = 1.0 / margin;
        self.hedging = hedging;
        self.exclusive_orders = exclusive_orders;
        self.trade_on_close = trade_on_close;
    }

    pub fn equity_curve(&self) -> &[f64] {
        &self.equity_curve
    }
}
