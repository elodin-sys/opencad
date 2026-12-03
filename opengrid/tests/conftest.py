def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "native: requires a running container runtime and pinned native solver image",
    )
