def pytest_addoption(parser):
    parser.addoption(
        "--pg-integration", action="store_true", help="Run isolated PostgreSQL tests"
    )
    parser.addoption(
        "--live-qwen", action="store_true", help="Include paid Qwen smoke test"
    )
