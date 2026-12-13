"""El umbral de RAM y el tope de paralelo por defecto viven en un solo sitio (`harness.execution.resources`)."""
from harness.execution import resources


def test_los_llamadores_no_traen_otro_numero():
    import inspect
    adm = inspect.signature(resources.check_ram_admission).parameters
    assert adm["min_free_gb"].default == resources.RAM_MIN_FREE_GB
    assert adm["parallel_min_free_gb"].default == resources.RAM_PARALLEL_MIN_FREE_GB
