import React, { useEffect, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, Segmented, Switch } from "../components/Ui";
import { fmtGiB } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

interface RecParams {
  vram_reserve_mib: number;
  ram_reserve_mib: number;
  resident_gib: number;
  max_context: number;
}

export const SettingsPage: React.FC = () => {
  const {
    version,
    dataDir,
    settings,
    hw,
    launcherUpdate,
    patchSettings,
    checkLauncherUpdate,
    setUpdateModalOpen,
    setConnectModalOpen,
    toast,
    t,
  } = useApp();

  const [autoModel, setAutoModel] = useState(settings.auto_model);
  const [wdStop, setWdStop] = useState(settings.watchdog_stop_cmd);
  const [wdStart, setWdStart] = useState(settings.watchdog_start_cmd);
  const [rec, setRec] = useState<RecParams | null>(null);
  const [checkingUpd, setCheckingUpd] = useState(false);

  useEffect(() => {
    invokeCmd<{ recommend?: RecParams }>("engine_check_env")
      .then((r) => {
        if (r?.recommend) setRec(r.recommend);
      })
      .catch(() => {});
  }, []);

  const gpu0 = hw?.data?.gpus?.[0];

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("set.title")}</h1>
          <div className="page-sub">{t("set.sub")}</div>
        </div>
      </div>

      {/* Appearance & Display */}
      <Card title={settings.lang === "zh" ? "外观与排版" : "Appearance & Typography"}>
        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "界面主题" : "Theme"}</div>
            <div className="setting-desc">
              {settings.lang === "zh"
                ? "Apple HIG 高对比度浅色 / 深色主题，针对 Windows DirectWrite 字体清晰度优化"
                : "High-contrast Apple HIG Light & Dark palettes tuned for crisp text legibility"}
            </div>
          </div>
          <Segmented
            value={settings.theme}
            onChange={(theme) => patchSettings({ theme })}
            options={[
              { key: "light", label: settings.lang === "zh" ? "浅色" : "Light" },
              { key: "dark", label: settings.lang === "zh" ? "深色" : "Dark" },
            ]}
          />
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "显示语言" : "Language"}</div>
            <div className="setting-desc">
              {settings.lang === "zh" ? "实时切换界面语言，无需重启" : "Switch interface language instantaneously"}
            </div>
          </div>
          <Segmented
            value={settings.lang}
            onChange={(lang) => patchSettings({ lang })}
            options={[
              { key: "zh", label: "简体中文" },
              { key: "en", label: "English" },
            ]}
          />
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "文字与界面缩放" : "UI Scale"}</div>
            <div className="setting-desc">
              {settings.lang === "zh"
                ? `高分屏下觉得文字偏小时可在此微调（当前 ${Math.round((settings.ui_scale || 1) * 100)}%）`
                : `Adjust native window zoom (${Math.round((settings.ui_scale || 1) * 100)}%)`}
            </div>
          </div>
          <Segmented
            small
            value={
              (["0.9", "1", "1.1", "1.25"].includes(String(Number((settings.ui_scale || 1).toFixed(2))))
                ? String(Number((settings.ui_scale || 1).toFixed(2)))
                : "1") as "0.9" | "1" | "1.1" | "1.25"
            }
            onChange={async (v) => {
              const next = Number(v);
              await patchSettings({ ui_scale: next });
              toast(
                settings.lang === "zh"
                  ? `界面缩放已切换为 ${Math.round(next * 100)}%`
                  : `UI scale set to ${Math.round(next * 100)}%`
              );
            }}
            options={[
              { key: "0.9", label: "90%" },
              { key: "1", label: "100%" },
              { key: "1.1", label: "110%" },
              { key: "1.25", label: "125%" },
            ]}
          />
        </div>
      </Card>

      {/* Window, Startup & Connection */}
      <Card title={settings.lang === "zh" ? "窗口、启动与连接" : "Window, Startup & Connection"}>
        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "关闭窗口时的行为" : "On Window Close"}</div>
            <div className="setting-desc">
              {settings.lang === "zh"
                ? "点击右上角关闭按钮时生效：每次询问 / 最小化到系统托盘 / 直接退出（引擎运行中会一并停止）"
                : "Applies whenever closing the window: Ask every time, minimize to system tray, or quit (stopping local engine if running)"}
            </div>
          </div>
          <Segmented
            small
            value={settings.close_action}
            onChange={(close_action) => patchSettings({ close_action })}
            options={[
              { key: "ask", label: settings.lang === "zh" ? "每次询问" : "Ask" },
              { key: "hide", label: settings.lang === "zh" ? "隐藏托盘" : "Tray" },
              { key: "exit", label: settings.lang === "zh" ? "直接退出" : "Quit" },
            ]}
          />
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "随 Windows 开机自启" : "Start with Windows"}</div>
            <div className="setting-desc">
              {settings.lang === "zh" ? "写入当前用户 HKCU Run 注册表，无需管理员权限" : "Uses HKCU Run key (no admin required)"}
            </div>
          </div>
          <Switch
            checked={settings.autostart}
            onChange={async (on) => {
              try {
                await invokeCmd("toggle_autostart", { on });
                await patchSettings({ autostart: on });
                toast(settings.lang === "zh" ? "开机自启设置已更新" : "Autostart updated");
              } catch (e) {
                toast(String(e));
              }
            }}
          />
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "连上引擎后自动加载模型" : "Auto-Load Model"}</div>
            <div className="setting-desc">{settings.lang === "zh" ? "留空表示不自动加载" : "Leave empty to disable"}</div>
          </div>
          <div className="row-gap" style={{ width: 290, flexWrap: "nowrap" }}>
            <input
              className="input mono"
              style={{ flex: 1, minWidth: 0 }}
              value={autoModel}
              onChange={(e) => setAutoModel(e.target.value)}
              placeholder="qwen3-235b"
            />
            <button
              type="button"
              className="btn btn-sm btn-secondary"
              onClick={async () => {
                await patchSettings({ auto_model: autoModel.trim() });
                toast(settings.lang === "zh" ? "已保存" : "Saved");
              }}
            >
              {t("common.save")}
            </button>
          </div>
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "当前引擎连接" : "Engine Upstream"}</div>
            <div className="setting-desc mono">{settings.upstream}</div>
          </div>
          <button type="button" className="btn btn-sm btn-secondary" onClick={() => setConnectModalOpen(true)}>
            {settings.lang === "zh" ? "修改连接" : "Edit Connection"}
          </button>
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "本地数据目录" : "Portable Data Directory"}</div>
            <div className="setting-desc mono">{dataDir || "basalt-launcher-data"}</div>
          </div>
          <button
            type="button"
            className="btn btn-sm btn-secondary"
            onClick={() => dataDir && invokeCmd("reveal_file", { path: dataDir }).catch(() => {})}
          >
            <Icon name="folder" size={14} />
            {t("common.openDir")}
          </button>
        </div>
      </Card>

      {/* Hardware Recommendation & Watchdog */}
      <div className="grid-2">
        <Card title={settings.lang === "zh" ? "硬件估算与推荐参数" : "Hardware Footprint & Suggested Params"}>
          <div className="kv-list">
            <div className="kv-row">
              <span className="kv-k">GPU VRAM</span>
              <span className="kv-v tabular">
                {gpu0 ? `${fmtGiB(gpu0.mem_used || 0)} / ${fmtGiB(gpu0.mem_total || 0)}` : "–"}
              </span>
            </div>
            <div className="kv-row">
              <span className="kv-k">System RAM</span>
              <span className="kv-v tabular">
                {hw?.data?.ram_total ? `${fmtGiB(hw.data.ram_used || 0)} / ${fmtGiB(hw.data.ram_total)}` : "–"}
              </span>
            </div>
            {rec && (
              <>
                <div className="kv-row">
                  <span className="kv-k">vram-reserve / ram-reserve</span>
                  <span className="kv-v mono">
                    {rec.vram_reserve_mib} MiB / {rec.ram_reserve_mib} MiB
                  </span>
                </div>
                <div className="kv-row">
                  <span className="kv-k">Suggested max-context</span>
                  <span className="kv-v mono">{rec.max_context.toLocaleString()}</span>
                </div>
              </>
            )}
          </div>
        </Card>

        <Card title={settings.lang === "zh" ? "守护脚本控制（Watchdog）" : "Watchdog Commands"}>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div>
              <label className="field-label">watchdog_stop_cmd</label>
              <input className="input mono" value={wdStop} onChange={(e) => setWdStop(e.target.value)} />
            </div>
            <div>
              <label className="field-label">watchdog_start_cmd</label>
              <input className="input mono" value={wdStart} onChange={(e) => setWdStart(e.target.value)} />
            </div>
            <div className="row-gap">
              <button
                type="button"
                className="btn btn-sm btn-primary"
                onClick={async () => {
                  await patchSettings({ watchdog_stop_cmd: wdStop.trim(), watchdog_start_cmd: wdStart.trim() });
                  toast(settings.lang === "zh" ? "已保存" : "Saved");
                }}
              >
                {t("common.save")}
              </button>
              {wdStop.trim() && (
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  onClick={async () => {
                    try {
                      await invokeCmd("run_watchdog_cmd", { cmd: wdStop.trim() });
                      toast("Watchdog stop executed");
                    } catch (e) {
                      toast(String(e));
                    }
                  }}
                >
                  {settings.lang === "zh" ? "停止守护" : "Stop Watchdog"}
                </button>
              )}
            </div>
          </div>
        </Card>
      </div>

      {/* Updates */}
      <Card
        title={settings.lang === "zh" ? "启动器版本与更新" : "Launcher Version & Self-Update"}
        right={<Chip tone="blue">v{version}</Chip>}
      >
        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{settings.lang === "zh" ? "启动时自动检查更新" : "Auto-Check on Startup"}</div>
            <div className="setting-desc">
              {launcherUpdate?.latest
                ? `${settings.lang === "zh" ? "最新 Release" : "Latest Release"}: ${launcherUpdate.latest}`
                : "GitHub Releases (YJLLLLLL/basalt-launcher)"}
            </div>
          </div>
          <div className="row-gap">
            <Switch
              checked={settings.auto_check_update}
              onChange={(auto_check_update) => patchSettings({ auto_check_update })}
            />
            <button
              type="button"
              className="btn btn-sm btn-secondary"
              disabled={checkingUpd}
              onClick={async () => {
                setCheckingUpd(true);
                try {
                  await checkLauncherUpdate(true);
                } finally {
                  setCheckingUpd(false);
                }
              }}
            >
              {checkingUpd
                ? settings.lang === "zh"
                  ? "检查中…"
                  : "Checking…"
                : settings.lang === "zh"
                ? "检查更新"
                : "Check Now"}
            </button>
            {launcherUpdate?.state === "outdated" && (
              <button type="button" className="btn btn-sm btn-primary" onClick={() => setUpdateModalOpen(true)}>
                {settings.lang === "zh" ? "查看新版" : "View Update"}
              </button>
            )}
          </div>
        </div>
      </Card>
    </div>
  );
};
