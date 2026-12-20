# -*- coding: utf-8 -*-
"""回归测试：逐页构建并切换，确认无异常 + 关键修复的静态断言。

按 gui.main() 的真实构造方式实例化，跑一遍全部页面。
"""
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gui

ERRORS = []


def main():
    settings, sources = gui.resolve_settings(
        {"upstream": "http://127.0.0.1:8080", "lang": "zh", "config": None}, None)
    up = gui.Upstream(settings["upstream"], settings["api_key"])
    root = gui.tk.Tk()
    S = 1.0
    try:
        S = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
        gui.S = S
    except Exception:
        pass
    gui.LANG = settings["lang"]
    app = gui.App(root, up, None, settings, sources)
    root.update()

    keys = list(getattr(app, "tab_keys", []))
    print(f"页面总数 {len(keys)}: {keys}\n")
    for k in keys:
        try:
            app.show(k)
            root.update()
            print(f"  ✓ {k}")
        except Exception as e:
            ERRORS.append((k, traceback.format_exc()))
            print(f"  ✗ {k}: {type(e).__name__}: {e}")

    # 再切一遍（模拟二次进入，验证重建后引用仍有效）
    print("\n二次切换:")
    for k in keys:
        try:
            app.show("ov")
            root.update()
            app.show(k)
            root.update()
        except Exception as e:
            ERRORS.append((f"{k}-2nd", traceback.format_exc()))
            print(f"  ✗ {k}: {type(e).__name__}: {e}")
    print("  （无输出表示全部通过）")

    checks = []
    try:
        a = gui.model_display("qwen4-35b-a3b")
        b = gui.model_display("Qwen4-35B-A3B-NVFP4.basalt")
        checks.append(("名称收敛 原版", a == b, f"{a} | {b}"))
        c = gui.model_display("qwen4-35b-a3b-abliterated")
        d = gui.model_display("Qwen4-35B-A3B-abliterated-NVFP4.basalt")
        checks.append(("名称收敛 abliterated", c == d == "Qwen4-35B-A3B-abliterated",
                       f"{c} | {d}"))
        # 旧 alias 与新 alias 必须指向同一个模型，否则界面上这模型会占两行
        e = gui.model_display("qwen4-35b-a3b-uncensored")
        checks.append(("旧 uncensored 兼容", e == "Qwen4-35B-A3B-abliterated", e))
        # 无审查版不能被误归成原版（剥离量化后缀时曾把 -abliterated 一起剥掉）
        checks.append(("abliterated≠原版",
                       gui.model_display("Qwen4-35B-A3B-abliterated-NVFP4.basalt")
                       != gui.model_display("Qwen4-35B-A3B-NVFP4.basalt"), ""))

        checks.append(("名称 顶栏==列表",
                       gui.model_display("qwen4-35b-a3b") == gui.model_display("Qwen4-35B-A3B"),
                       ""))
    except Exception as e:
        checks.append(("名称收敛", False, str(e)))
    try:
        v, r, kk = gui.fit_verdict(32.0, 11.94, 33.9)
        sp = gui.fit_speed_hint(r, None)
        checks.append(("适配 32GB@本机", kk == gui.FIT_OK and sp == "45–65", f"{kk} / {sp}"))
        # 120 GB 超过本机 11.9 GiB 显存与 33.9 GiB 内存，但 fit_verdict 的判据是
        # 「内存能否放下 KV/运行时 + 部分页缓存」：33.9-6=27.9 GiB ≥ 120*0.12=14.4 →
        # FIT_TIGHT（能启动、专家大量换入）。旧断言写的是 FIT_NO，是 1.1.5 时期
        # 加上「内存不够才判 NO」之前的口径，已由 32GB 那项与引擎实测取代。
        v2, r2, k2 = gui.fit_verdict(120.0, 11.94, 33.9)
        checks.append(("适配 120GB@本机", k2 == gui.FIT_TIGHT, f"{k2}"))
    except Exception as e:
        checks.append(("适配判断", False, str(e)))
    try:
        checks.append(("req_list 数字", gui.req_list({"requests": 42}) == [], ""))
        checks.append(("req_list 列表", gui.req_list({"requests": [1]}) == [1], ""))
    except Exception as e:
        checks.append(("req_list", False, str(e)))
    try:
        u = gui.Upstream("http://h", "k")
        rq = u._req("v1/load")
        checks.append(("URL 前导斜杠", rq.full_url == "http://h/v1/load", rq.full_url))
    except Exception as e:
        checks.append(("URL 前导斜杠", False, str(e)))

    # i18n 完整性：代码里 tr("...") 引用的每个 key 都必须在 STR 里存在。
    # 踩过：tr() 找不到 key 时直接 return key，模型库读文档失败时界面就印出
    # 字面量 "models.failed"，还被当成模型名填进表格和详情标题。
    try:
        import re as _re
        _src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "gui.py"), encoding="utf-8").read()
        # 动态前缀（tr("tab." + key) 之类）在源码里只到点号结尾，不算缺失
        _keys = {k for k in _re.findall(r'tr\("([a-zA-Z0-9_.]+)"', _src)
                 if not k.endswith(".")}
        _miss = sorted(k for k in _keys if k not in gui.STR)
        checks.append(("i18n key 齐全", not _miss,
                       f"{len(_keys)} 引用 / {len(gui.STR)} 定义"
                       + (f"　缺: {', '.join(_miss)}" if _miss else "")))
    except Exception as e:
        checks.append(("i18n key 齐全", False, str(e)))

    print("\n静态检查:")
    for name, ok, extra in checks:
        print(f"  {'✓' if ok else '✗'} {name:<18s} {extra}")
        if not ok:
            ERRORS.append((name, extra))

    try:
        root.destroy()
    except Exception:
        pass

    print("\n==== 结果:", "全部通过" if not ERRORS else f"{len(ERRORS)} 项失败", "====")
    for k, tb in ERRORS:
        print(f"\n--- {k} ---\n{tb}")
    return 0 if not ERRORS else 1


if __name__ == "__main__":
    sys.exit(main())
