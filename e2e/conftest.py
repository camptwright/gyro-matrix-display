def pytest_addoption(parser):
    parser.addoption("--update-screenshots", action="store_true", help="rewrite the baseline screenshots")
