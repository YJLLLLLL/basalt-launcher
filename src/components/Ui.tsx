import React, { useState } from "react";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
import { MarkdownView } from "./MarkdownView";

export const Card: React.FC<{
  title?: string;
  subtitle?: string;
  right?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}> = ({ title, subtitle, right, children, className }) => (
  <section className={`card ${className || ""}`}>
    {(title || subtitle || right) && (
      <div className="card-header">
        <div>
          {title && <h2 className="card-title">{title}</h2>}
          {subtitle && <div className="card-subtitle">{subtitle}</div>}
        </div>
        {right && <div className="card-right">{right}</div>}
      </div>
    )}
    {children}
  </section>
);

export const MetricWell: React.FC<{
  label: string;
  value: string;
  sub?: string;
  accent?: string;
}> = ({ label, value, sub, accent }) => (
  <div className="metric-well">
    <div className="metric-label">{label}</div>
    <div className="metric-value" style={accent ? { color: accent } : undefined}>
      {value}
    </div>
    {sub && <div className="metric-sub">{sub}</div>}
  </div>
);

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  small,
}: {
  options: Array<{ key: T; label: string }>;
  value: T;
  onChange: (key: T) => void;
  small?: boolean;
}) {
  return (
    <div className={`seg ${small ? "seg-sm" : ""}`} role="tablist">
      {options.map((opt) => (
        <button
          key={opt.key}
          type="button"
          role="tab"
          aria-selected={opt.key === value}
          className={`seg-btn ${opt.key === value ? "active" : ""}`}
          onClick={() => onChange(opt.key)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

export const Switch: React.FC<{ checked: boolean; onChange: (v: boolean) => void; id?: string }> = ({
  checked,
  onChange,
  id,
}) => (
  <button
    id={id}
    type="button"
    role="switch"
    aria-checked={checked}
    className={`switch ${checked ? "on" : ""}`}
    onClick={() => onChange(!checked)}
  >
    <span className="switch-knob" />
  </button>
);

export const Chip: React.FC<{
  tone?: "blue" | "green" | "orange" | "red" | "teal" | "gray";
  children: React.ReactNode;
}> = ({ tone = "gray", children }) => <span className={`chip chip-${tone}`}>{children}</span>;

export const MeterBar: React.FC<{ frac: number; color: string; height?: number }> = ({
  frac,
  color,
  height = 7,
}) => {
  const pct = Math.max(0, Math.min(100, (Number.isFinite(frac) ? frac : 0) * 100));
  return (
    <div className="meter-track" style={{ height }}>
      <div className="meter-fill" style={{ width: `${pct}%`, background: color }} />
    </div>
  );
};

export const SegBar: React.FC<{
  segments: Array<{ frac: number; color: string }>;
  height?: number;
}> = ({ segments, height = 7 }) => (
  <div className="meter-track" style={{ height }}>
    {segments
      .filter((s) => s.frac > 0.001)
      .map((s, idx) => (
        <div
          key={idx}
          className="meter-fill"
          style={{ width: `${Math.min(100, s.frac * 100)}%`, background: s.color }}
        />
      ))}
  </div>
);

export const ToastHost: React.FC = () => {
  const { toasts } = useApp();
  if (!toasts.length) return null;
  return (
    <div className="toast-host">
      {toasts.map((item) => (
        <div key={item.id} className="toast">
          {item.text}
        </div>
      ))}
    </div>
  );
};

export const ConnectModal: React.FC = () => {
  const { settings, connectModalOpen, setConnectModalOpen, patchSettings, toast, t } = useApp();
  const [url, setUrl] = useState(settings.upstream);
  const [apiKey, setApiKey] = useState(settings.api_key);
  const [saving, setSaving] = useState(false);

  React.useEffect(() => {
    if (connectModalOpen) {
      setUrl(settings.upstream);
      setApiKey(settings.api_key);
    }
  }, [connectModalOpen, settings.upstream, settings.api_key]);

  if (!connectModalOpen) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await patchSettings({ upstream: url.trim() || "http://127.0.0.1:8080", api_key: apiKey.trim() });
      toast(settings.lang === "zh" ? "连接设置已更新" : "Connection updated");
      setConnectModalOpen(false);
    } catch (err) {
      toast(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={() => setConnectModalOpen(false)}>
      <form className="modal-card" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="modal-title">
          {settings.lang === "zh" ? "连接到 Basalt 引擎" : "Connect to Basalt Engine"}
        </div>
        <div>
          <label className="field-label" htmlFor="conn-url">
            {settings.lang === "zh" ? "引擎地址（本机或局域网 IP）" : "Upstream URL (Local or LAN)"}
          </label>
          <input
            id="conn-url"
            className="input mono"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="http://127.0.0.1:8080"
          />
        </div>
        <div>
          <label className="field-label" htmlFor="conn-key">
            {settings.lang === "zh" ? "API Key（留空则不带鉴权头）" : "API Key (optional)"}
          </label>
          <input
            id="conn-key"
            type="password"
            className="input mono"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="sk-..."
          />
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={() => setConnectModalOpen(false)}>
            {t("common.cancel")}
          </button>
          <button type="submit" className="btn btn-primary" disabled={saving}>
            {t("common.save")}
          </button>
        </div>
      </form>
    </div>
  );
};

export const UpdateModal: React.FC = () => {
  const { launcherUpdate, updateModalOpen, setUpdateModalOpen, settings, toast, t } = useApp();
  const [busy, setBusy] = useState(false);
  const [downloadedPath, setDownloadedPath] = useState(settings.pending_update || "");

  if (!updateModalOpen || !launcherUpdate?.release) return null;
  const rel = launcherUpdate.release;

  const handleDownload = async () => {
    setBusy(true);
    try {
      const path = await invokeCmd<string>("download_update_launcher", { release: rel });
      setDownloadedPath(path);
      toast(settings.lang === "zh" ? "新版本下载完成，点击立即重启更新" : "Update downloaded — click Restart to apply");
    } catch (e) {
      toast(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleInstall = async () => {
    try {
      await invokeCmd("install_update_and_restart", { newExePath: downloadedPath });
    } catch (e) {
      toast(String(e));
    }
  };

  return (
    <div className="modal-backdrop" onClick={() => setUpdateModalOpen(false)}>
      <div role="dialog" aria-modal="true" className="modal-card" style={{ maxWidth: 560 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-title">
          {settings.lang === "zh" ? `发现启动器新版本 ${rel.tag}` : `Launcher Update Available: ${rel.tag}`}
        </div>
        <div className="modal-notes-box">
          {rel.body ? (
            <MarkdownView text={rel.body} />
          ) : (
            <div style={{ color: "var(--text-secondary)", fontSize: 13 }}>
              {settings.lang === "zh" ? "暂无更新说明" : "No release notes provided."}
            </div>
          )}
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={() => setUpdateModalOpen(false)}>
            {t("common.close")}
          </button>
          {downloadedPath ? (
            <button type="button" className="btn btn-primary" onClick={handleInstall}>
              {settings.lang === "zh" ? "立即重启并更新" : "Restart & Install"}
            </button>
          ) : (
            <button type="button" className="btn btn-primary" disabled={busy} onClick={handleDownload}>
              {busy
                ? settings.lang === "zh"
                  ? "正在下载…"
                  : "Downloading…"
                : settings.lang === "zh"
                ? "下载更新"
                : "Download Update"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

export const CloseModal: React.FC = () => {
  const { closeModalOpen, setCloseModalOpen, settings, patchSettings } = useApp();
  const [remember, setRemember] = useState(false);

  if (!closeModalOpen) return null;

  const act = async (mode: "hide" | "exit" | "exit_keep") => {
    if (remember && (mode === "hide" || mode === "exit")) {
      await patchSettings({ close_action: mode });
    }
    setCloseModalOpen(false);
    await invokeCmd("perform_window_close", { action: mode });
  };

  return (
    <div className="modal-backdrop" onClick={() => setCloseModalOpen(false)}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-title">
          {settings.lang === "zh" ? "关闭 Basalt 启动器" : "Close Basalt Launcher"}
        </div>
        <div style={{ color: "var(--text-secondary)", fontSize: 13.5 }}>
          {settings.lang === "zh"
            ? "当前有本程序拉起的 Basalt 推理引擎正在运行。关闭窗口时希望如何处理？"
            : "A local Basalt engine started by this launcher is currently running. What should happen when closing the window?"}
        </div>
        <label className="row-gap" style={{ cursor: "pointer", fontSize: 13 }}>
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          <span>{settings.lang === "zh" ? "记住我的选择（之后可在设置页修改）" : "Remember my choice"}</span>
        </label>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={() => setCloseModalOpen(false)}>
            {settings.lang === "zh" ? "取消" : "Cancel"}
          </button>
          <button type="button" className="btn btn-secondary" onClick={() => act("hide")}>
            {settings.lang === "zh" ? "最小化到托盘（保持引擎运行）" : "Minimize to Tray"}
          </button>
          <button type="button" className="btn btn-danger" onClick={() => act("exit")}>
            {settings.lang === "zh" ? "退出并停止引擎" : "Quit & Stop Engine"}
          </button>
        </div>
      </div>
    </div>
  );
};
