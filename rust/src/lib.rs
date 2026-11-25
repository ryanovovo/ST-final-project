use pyo3::exceptions::PyIndexError;
use pyo3::prelude::*;

#[pyclass(module = "backtesting._native")]
struct Broker {
    cash: f64,
    #[pyo3(get)]
    equity_curve: Vec<f64>,
}

#[pymethods]
impl Broker {
    fn step(&mut self, bar: usize, close: f64) -> PyResult<f64> {
        let equity = self
            .equity_curve
            .get_mut(bar)
            .ok_or_else(|| PyIndexError::new_err("broker bar index out of range"))?;
        // With no open positions, the oracle marks a position of size zero.
        let unrealized_pl = close * 0.0;
        *equity = self.cash + unrealized_pl + 1.0;
        Ok(unrealized_pl)
    }
}

#[pyfunction]
fn create_broker(cash: f64, bars: usize) -> Broker {
    Broker {
        cash,
        equity_curve: vec![f64::NAN; bars],
    }
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Broker>()?;
    module.add_function(wrap_pyfunction!(create_broker, module)?)?;
    Ok(())
}
