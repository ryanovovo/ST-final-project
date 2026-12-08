pub mod broker;

#[cfg(feature = "python")]
mod python {
    use super::broker::{Broker, BrokerError, OrderId, TradeId, Warning};

    use pyo3::exceptions::{PyAssertionError, PyIndexError, PyValueError};
    use pyo3::prelude::*;

    fn python_error(error: BrokerError) -> PyErr {
        match error {
            BrokerError::OutOfMoney => Python::with_gil(|py| {
                match py
                    .import("backtesting.backtesting")
                    .and_then(|module| module.getattr("_OutOfMoneyError"))
                    .and_then(|exception| exception.call0())
                {
                    Ok(exception) => PyErr::from_value(exception),
                    Err(import_error) => import_error,
                }
            }),
            BrokerError::Assertion(message) => PyAssertionError::new_err(message),
            BrokerError::InvalidIndex(message) => PyIndexError::new_err(message),
            BrokerError::InvalidValue(message) => PyValueError::new_err(message),
            BrokerError::Unsupported(message) => Python::with_gil(|py| {
                match py
                    .import("backtesting.backtesting")
                    .and_then(|module| module.getattr("UnsupportedEngineFeatureError"))
                    .and_then(|exception| exception.call1((message,)))
                {
                    Ok(exception) => PyErr::from_value(exception),
                    Err(import_error) => import_error,
                }
            }),
        }
    }

    #[pyclass(name = "Broker", module = "backtesting._native")]
    struct PyBroker {
        broker: Broker,
    }

    #[pymethods]
    impl PyBroker {
        fn configure(
            &mut self,
            margin: f64,
            hedging: bool,
            exclusive_orders: bool,
            trade_on_close: bool,
        ) {
            self.broker
                .configure(margin, hedging, exclusive_orders, trade_on_close);
        }
        #[getter]
        fn cash(&self) -> f64 {
            self.broker.cash()
        }

        #[getter]
        fn equity_curve(&self) -> Vec<f64> {
            self.broker.equity_curve().to_vec()
        }

        fn set_prices(
            &mut self,
            open: Vec<f64>,
            high: Vec<f64>,
            low: Vec<f64>,
            close: Vec<f64>,
        ) -> PyResult<()> {
            self.broker
                .set_prices(open, high, low, close)
                .map_err(python_error)
        }

        #[pyo3(signature = (size, limit=None, stop=None, sl=None, tp=None))]
        fn submit_order(
            &mut self,
            size: f64,
            limit: Option<f64>,
            stop: Option<f64>,
            sl: Option<f64>,
            tp: Option<f64>,
        ) -> PyResult<OrderId> {
            self.broker
                .submit_order(size, limit, stop, sl, tp)
                .map_err(python_error)
        }

        fn submit_close(&mut self, trade_id: TradeId, portion: f64) -> PyResult<()> {
            self.broker
                .submit_close(trade_id, portion)
                .map_err(python_error)
        }

        fn cancel(&mut self, id: OrderId) -> PyResult<()> {
            self.broker.cancel(id).map_err(python_error)
        }

        #[pyo3(signature = (trade_id, is_stop, price=None))]
        fn set_contingent(
            &mut self,
            trade_id: TradeId,
            is_stop: bool,
            price: Option<f64>,
        ) -> PyResult<()> {
            self.broker
                .set_contingent(trade_id, is_stop, price)
                .map_err(python_error)
        }

        fn trade_contingent(&self, id: TradeId) -> PyResult<(Option<OrderId>, Option<OrderId>)> {
            self.broker.trade_contingent(id).map_err(python_error)
        }

        fn pending_orders(&self) -> Vec<OrderId> {
            self.broker.pending_orders()
        }

        fn active_trades(&self) -> Vec<TradeId> {
            self.broker.active_trades()
        }

        fn closed_trades(&self) -> Vec<TradeId> {
            self.broker.closed_trades()
        }

        fn order(&self, id: OrderId) -> PyResult<(f64, Option<TradeId>)> {
            self.broker.order(id).map_err(python_error)
        }

        fn order_size_is_float(&self, id: OrderId) -> PyResult<bool> {
            self.broker.order_size_is_float(id).map_err(python_error)
        }

        fn order_prices(
            &self,
            id: OrderId,
        ) -> PyResult<(Option<f64>, Option<f64>, Option<f64>, Option<f64>)> {
            self.broker.order_prices(id).map_err(python_error)
        }

        fn trade_source(&self, id: TradeId) -> PyResult<(i64, f64, usize, OrderId)> {
            self.broker.trade_source(id).map_err(python_error)
        }

        fn trade_size_is_float(&self, id: TradeId) -> PyResult<bool> {
            self.broker.trade_size_is_float(id).map_err(python_error)
        }

        fn trade_exit(&self, id: TradeId) -> PyResult<(Option<f64>, Option<usize>, f64, u8)> {
            self.broker.trade_exit(id).map_err(python_error)
        }

        fn trade_pl(&self, id: TradeId, mark: f64) -> PyResult<f64> {
            self.broker.trade_pl(id, mark).map_err(python_error)
        }

        fn trade_return(&self, id: TradeId, mark: f64) -> PyResult<f64> {
            self.broker.trade_return(id, mark).map_err(python_error)
        }

        fn trade_value(&self, id: TradeId, mark: f64) -> PyResult<f64> {
            self.broker.trade_value(id, mark).map_err(python_error)
        }

        fn position_size(&self) -> i128 {
            self.broker.position_size()
        }

        fn position_initial_value(&self) -> f64 {
            self.broker.position_initial_value()
        }

        fn position_pl(&self, close: f64) -> f64 {
            self.broker.position_pl(close)
        }

        fn equity(&self, close: f64) -> f64 {
            self.broker.equity(close)
        }

        fn margin_available(&self, close: f64) -> f64 {
            self.broker.margin_available(close)
        }

        fn step(
            slf: Py<Self>,
            py: Python<'_>,
            index: usize,
            warn: &Bound<'_, PyAny>,
        ) -> PyResult<()> {
            let mut step = slf
                .borrow(py)
                .broker
                .begin_step(index)
                .map_err(python_error)?;
            loop {
                let next = slf
                    .borrow_mut(py)
                    .broker
                    .advance(&mut step)
                    .map_err(python_error)?;
                let Some((id, warning)) = next else {
                    return Ok(());
                };
                // A Python warning handler may inspect or change the broker.
                let kind = match warning {
                    Warning::Contingent => "contingent",
                    Warning::RelativeOrderInsufficientMargin => "relative-sized order",
                    Warning::OrderInsufficientMargin => "order",
                };
                warn.call1((kind,))?;
                slf.borrow_mut(py)
                    .broker
                    .finish_warned_order(id)
                    .map_err(python_error)?;
            }
        }
    }

    #[pyfunction]
    fn create_broker(
        cash: f64,
        bars: usize,
        spread: f64,
        fixed_commission: f64,
        relative_commission: f64,
    ) -> PyBroker {
        PyBroker {
            broker: Broker::new(cash, bars, spread, fixed_commission, relative_commission),
        }
    }

    #[pymodule]
    fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
        module.add_class::<PyBroker>()?;
        module.add_function(wrap_pyfunction!(create_broker, module)?)?;
        Ok(())
    }
}
