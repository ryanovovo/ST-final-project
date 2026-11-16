use pyo3::exceptions::PyNotImplementedError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

#[pyfunction]
#[pyo3(signature = (**_kwargs))]
fn create_broker(_kwargs: Option<&Bound<'_, PyDict>>) -> PyResult<()> {
    Err(PyNotImplementedError::new_err(
        "The Rust broker is not implemented yet (issue #53)",
    ))
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(create_broker, module)?)?;
    Ok(())
}
