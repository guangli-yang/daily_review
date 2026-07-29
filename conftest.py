# 根 conftest：阻止 pytest 把 tests/fixtures 下的独立验证脚本当作测试用例收集。
# 这些脚本（如 step5_opencode_test.py）在模块顶层调用 sys.exit，被收集时会直接退出，
# 导致 `pytest` 整体崩溃。排除后它们仍可手动 `python tests/fixtures/xxx.py` 运行。
collect_ignore_glob = ["tests/fixtures/*.py"]
