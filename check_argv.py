"""静态自检：不启动 GUI，只验证 engine_argv() 能拼出一条正确的引擎命令。

启动器最关键的一点是"它拼出来的命令真的能跑"。这个脚本把这件事从
"点按钮看结果"里剥出来，单独跑，失败了能立刻看出是哪一段缺失。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gui  # noqa: E402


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
        self.up = type("U", (), {"key": "basalt-lab-853f8d64ca5925c1351857a7"})()


def main():
    cfg = r"D:\Basalt\basalt_config.json"
    f = Fake(cfg)
    c, d, exe = f.eng_detect()
    ok = True

    print("配置      :", c)
    print("引擎根目录:", d)
    print("引擎 exe  :", exe)
    if not exe or not os.path.isfile(exe):
        print("  [!] 没找到 basalt.exe")
        ok = False
    elif "v0.7.3" not in exe:
        print("  [!] 选到的不是最新版本")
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
    checks = [
        ("exe 存在", os.path.isfile(argv[0]), argv[0]),
        ("有 serve", argv[1] == "serve", argv[1]),
        ("--config 指向配置文件", argv[3] == cfg, argv[3]),
        ("--python 是 venv", "--python" in argv and ".venv" in argv[argv.index("--python") + 1],
         argv[argv.index("--python") + 1] if "--python" in argv else "(缺)"),
        ("venv python 存在",
         os.path.isfile(argv[argv.index("--python") + 1]) if "--python" in argv else False, ""),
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
    f._cfg_override = r"D:\Basalt\basalt_config.json"
    argv2, _, _ = gui.App.engine_argv(f)
    same = argv2 and argv2[3] == r"D:\Basalt\basalt_config.json"
    print(("  [OK] " if same else "  [!!] ") + "_cfg_override 会覆盖 --config")
    ok = ok and bool(same)

    print()
    print("结果:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
