import React, { useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, Segmented, Switch } from "../components/Ui";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

export const SettingsPage: React.FC = () => {
  const {
    version,
    dataDir,
    settings,
    launcherUpdate,
    patchSettings,
    checkLauncherUpdate,
    setUpdateModalOpen,
    setConnectModalOpen,
    toast,
    t,
  } = useApp();

  const zh = settings.lang === "zh";
  const [autoModel, setAutoModel] = useState(settings.auto_model);
  const [wdStop, setWdStop] = useState(settings.watchdog_stop_cmd);
  const [wdStart, setWdStart] = useState(settings.watchdog_start_cmd);
  const [advOpen, setAdvOpen] = useState(false);
  const [checkingUpd, setCheckingUpd] = useState(false);

  const hasWatchdog = Boolean(wdStop.trim() || wdStart.trim());

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("set.title")}</h1>
          <div className="page-sub">{t("set.sub")}</div>
        </div>
      </div>

      {/* Appearance & Display */}
      <Card title={zh ? "外观与排版" : "Appearance & Typography"}>
        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "界面主题" : "Theme"}</div>
            <div className="setting-desc">
              {zh
                ? "Apple HIG 高对比度浅色 / 深色主题，针对 Windows DirectWrite 字体清晰度优化"
                : "High-contrast Apple HIG Light & Dark palettes tuned for crisp text legibility"}
            </div>
          </div>
          <Segmented
            value={settings.theme}
            onChange={(theme) => patchSettings({ theme })}
            options={[
              { key: "light", label: zh ? "浅色" : "Light" },
              { key: "dark", label: zh ? "深色" : "Dark" },
            ]}
          />
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "显示语言" : "Language"}</div>
            <div className="setting-desc">
              {zh ? "实时切换界面语言，无需重启" : "Switch interface language instantaneously"}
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
            <div className="setting-name">{zh ? "文字与界面缩放" : "UI Scale"}</div>
            <div className="setting-desc">
              {zh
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
                zh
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
      <Card title={zh ? "窗口、启动与连接" : "Window, Startup & Connection"}>
        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "关闭窗口时的行为" : "On Window Close"}</div>
            <div className="setting-desc">
              {zh
                ? "点击右上角关闭按钮时生效：每次询问 / 最小化到系统托盘 / 直接退出（引擎运行中会一并停止）"
                : "Applies whenever closing the window: Ask every time, minimize to system tray, or quit (stopping local engine if running)"}
            </div>
          </div>
          <Segmented
            small
            value={settings.close_action}
            onChange={(close_action) => patchSettings({ close_action })}
            options={[
              { key: "ask", label: zh ? "每次询问" : "Ask" },
              { key: "hide", label: zh ? "隐藏托盘" : "Tray" },
              { key: "exit", label: zh ? "直接退出" : "Quit" },
            ]}
          />
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "随 Windows 开机自启" : "Start with Windows"}</div>
            <div className="setting-desc">
              {zh ? "写入当前用户 HKCU Run 注册表，无需管理员权限" : "Uses HKCU Run key (no admin required)"}
            </div>
          </div>
          <Switch
            checked={settings.autostart}
            onChange={async (on) => {
              try {
                await invokeCmd("toggle_autostart", { on });
                await patchSettings({ autostart: on });
                toast(zh ? "开机自启设置已更新" : "Autostart updated");
              } catch (e) {
                toast(String(e));
              }
            }}
          />
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "连上引擎后自动加载模型" : "Auto-Load Model"}</div>
            <div className="setting-desc">{zh ? "留空表示不自动加载" : "Leave empty to disable"}</div>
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
                toast(zh ? "已保存" : "Saved");
              }}
            >
              {t("common.save")}
            </button>
          </div>
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "当前引擎连接" : "Engine Upstream"}</div>
            <div className="setting-desc mono">{settings.upstream}</div>
          </div>
          <button type="button" className="btn btn-sm btn-secondary" onClick={() => setConnectModalOpen(true)}>
            {zh ? "修改连接" : "Edit Connection"}
          </button>
        </div>

        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "本地数据目录" : "Portable Data Directory"}</div>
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

      {/* Updates */}
      <Card
        title={zh ? "启动器版本与更新" : "Launcher Version & Self-Update"}
        right={<Chip tone="blue">v{version}</Chip>}
      >
        <div className="setting-row">
          <div className="setting-info">
            <div className="setting-name">{zh ? "启动时自动检查更新" : "Auto-Check on Startup"}</div>
            <div className="setting-desc">
              {launcherUpdate?.latest
                ? `${zh ? "最新 Release" : "Latest Release"}: ${launcherUpdate.latest}`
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
                ? zh
                  ? "检查中…"
                  : "Checking…"
                : zh
                ? "检查更新"
                : "Check Now"}
            </button>
            {launcherUpdate?.state === "outdated" && (
              <button type="button" className="btn btn-sm btn-primary" onClick={() => setUpdateModalOpen(true)}>
                {zh ? "查看新版" : "View Update"}
              </button>
            )}
          </div>
        </div>
      </Card>

      {/* Collapsible Advanced & Developer Options (Watchdog) */}
      <section className="card">
        <div
          className="row-between"
          style={{ cursor: "pointer", userSelect: "none", gap: 12 }}
          onClick={() => setAdvOpen((v) => !v)}
        >
          <div>
            <h2 className="card-title">{zh ? "高级与开发者选项" : "Advanced & Developer Options"}</h2>
            <div className="card-subtitle">
              {zh
                ? "外部守护脚本命令（Watchdog）— 仅在使用自定义守护脚本管理引擎时需要配置"
                : "External Watchdog commands — only needed if managing Basalt via custom daemon scripts"}
            </div>
          </div>
          <div className="row-gap">
            {hasWatchdog && <Chip tone="blue">{zh ? "已配置守护命令" : "Watchdog Active"}</Chip>}
            <button
              type="button"
              id="btn-toggle-advanced"
              className="btn btn-sm btn-ghost"
              aria-expanded={advOpen}
              onClick={(e) => {
                e.stopPropagation();
                setAdvOpen((v) => !v);
              }}
            >
              {advOpen ? (zh ? "收起 ▴" : "Hide ▴") : zh ? "展开 ▾" : "Expand ▾"}
            </button>
          </div>
        </div>

        {advOpen && (
          <div
            style={{
              marginTop: 14,
              paddingTop: 14,
              borderTop: "1px solid var(--border-hairline)",
              display: "flex",
              flexDirection: "column",
              gap: 12,
            }}
          >
            <div className="grid-2">
              <div>
                <label className="field-label">watchdog_stop_cmd</label>
                <input
                  className="input mono"
                  value={wdStop}
                  onChange={(e) => setWdStop(e.target.value)}
                  placeholder={zh ? "停止外部守护脚本的命令（可选）" : "Command to stop external watchdog (optional)"}
                />
              </div>
              <div>
                <label className="field-label">watchdog_start_cmd</label>
                <input
                  className="input mono"
                  value={wdStart}
                  onChange={(e) => setWdStart(e.target.value)}
                  placeholder={zh ? "启动外部守护脚本的命令（可选）" : "Command to start external watchdog (optional)"}
                />
              </div>
            </div>
            <div className="row-gap">
              <button
                type="button"
                className="btn btn-sm btn-primary"
                onClick={async () => {
                  await patchSettings({ watchdog_stop_cmd: wdStop.trim(), watchdog_start_cmd: wdStart.trim() });
                  toast(zh ? "已保存" : "Saved");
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
                      toast(zh ? "已执行停止守护命令" : "Watchdog stop executed");
                    } catch (e) {
                      toast(String(e));
                    }
                  }}
                >
                  {zh ? "停止守护" : "Stop Watchdog"}
                </button>
              )}
            </div>
          </div>
        )}
      </section>
    </div>
  );
};
