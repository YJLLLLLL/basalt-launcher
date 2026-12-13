"""静态自检：不启动 GUI，只验证 engine_argv() 能拼出一条正确的引擎命令。

启动器最关键的一点是"它拼出来的命令真的能跑"。这个脚本把这件事从
"点按钮看结果"里剥出来，单独跑，失败了能立刻看出是哪一段缺失。

用法（在自己机器上跑，需要先有真实的引擎与配置）：

    set BASALT_CFG=D:\\Basalt\\basalt_config.json
    python check_argv.py

`BASALT_CFG` 不给时，会尝试从 `BASALT_ENGINE_CONFIG` 环境变量或
当前目录的 `basalt_config.json` 读取。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gui  # noqa: E402

# 只用于拼命令的自检，不是真实密钥；真实 key 由配置文件的 api_key 提供。
DUMMY_KEY = "self-test-key"


class Fake:
    """只带 engine_argv 所需属性的最小替身。"""
    eng_detect = gui.App.eng_detect
    _newest_engine_bin = staticmethod(gui.App._newest_engine_bin)

    def __init__(self, cfg):
        self.engine_cwd = os.path.dirname(cfg)
        self.engine_config = cfg
        self.eng_exe = ""
        self.eng_cfg_path = cfg
        self.eng_engine_dir = ""
        self._cfg_override = None
        self.settings = {"engine_config": cfg}
        self.up = type("U", (), {"key": DUMMY_KEY})()


def main():
    cfg = (os.environ.get("BASALT_CFG")
           or os.environ.get("BASALT_ENGINE_CONFIG")
           or os.path.join(os.getcwd(), "basalt_config.json"))
    if not os.path.isfile(cfg):
        print("未找到配置文件:", cfg)
        print("请设置 BASALT_CFG 指向你的 basalt_config.json")
        return 1

    f = Fake(cfg)
    c, d, exe = f.eng_detect()
    ok = True

    print("配置      :", c)
    print("引擎根目录:", d)
    print("引擎 exe  :", exe)
    if not exe or not os.path.isfile(exe):
        print("  [!] 没找到 basalt.exe")
        ok = False

    f.eng_exe = exe
    f.eng_engine_dir = d
    argv, cwd, err = gui.App.engine_argv(f)
    if not argv:
        print("  [!] engine_argv 失败:", err)
        return 1
    print("cwd       :", cwd)
    print("argv      :")
    for a in argv:
        print("   ", a)

    # 逐项断言
    has_py = "--python" in argv
    py_path = argv[argv.index("--python") + 1] if has_py else ""
    checks = [
        ("exe 存在", os.path.isfile(argv[0]), argv[0]),
        ("有 serve", argv[1] == "serve", argv[1]),
        ("--config 指向配置文件", argv[3] == cfg, argv[3]),
        ("--python 是 venv", has_py and ".venv" in py_path, py_path),
        ("venv python 存在", bool(py_path) and os.path.isfile(py_path), py_path),
        ("带 --api-key", "--api-key" in argv, ""),
        ("cwd = 配置目录", os.path.normcase(cwd) == os.path.normcase(os.path.dirname(cfg)), cwd),
        # 这条是上面 cwd 断言的原因：models/ 是相对 cwd 解析的
        ("cwd 下能找到 models 目录", os.path.isdir(os.path.join(cwd, "models")), ""),
    ]
    print()
    for name, cond, extra in checks:
        print(("  [OK] " if cond else "  [!!] ") + name + (f"  {extra}" if extra and not cond else ""))
        ok = ok and bool(cond)

    # 单模型覆盖（切换模型路径）
    f._cfg_override = cfg
    argv2, _, _ = gui.App.engine_argv(f)
    same = bool(argv2) and argv2[3] == cfg
    print(("  [OK] " if same else "  [!!] ") + "_cfg_override 会覆盖 --config")
    ok = ok and bool(same)

    print()
    print("结果:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
