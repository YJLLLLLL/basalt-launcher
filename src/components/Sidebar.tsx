import React from "react";
import { useApp } from "../lib/store";
import type { NavKey } from "../lib/types";
import { Icon } from "./Icons";
import { Segmented } from "./Ui";

const GROUPS_LOCAL: Array<{ label: string; keys: NavKey[] }> = [
  { label: "nav.monitor", keys: ["ov", "slots", "hw"] },
  { label: "nav.engine", keys: ["eng", "models"] },
  { label: "nav.work", keys: ["run", "chat"] },
  { label: "nav.system", keys: ["svc", "set"] },
];

const GROUPS_CLIENT: Array<{ label: string; keys: NavKey[] }> = [
  { label: "nav.monitor", keys: ["ov", "slots", "hw"] },
  { label: "nav.modelsOnly", keys: ["models"] },
  { label: "nav.work", keys: ["run", "chat"] },
  { label: "nav.system", keys: ["svc", "set"] },
];

export const Sidebar: React.FC = () => {
  const { localMode, navKey, navigate, settings, patchSettings, t } = useApp();
  const groups = localMode ? GROUPS_LOCAL : GROUPS_CLIENT;

  return (
    <aside className="sidebar" aria-label="Main navigation">
      <div className="sidebar-groups">
        {groups.map((grp) => (
          <div key={grp.label}>
            <div className="nav-group-title">{t(grp.label)}</div>
            <div className="nav-list">
              {grp.keys.map((k) => (
                <button
                  key={k}
                  id={`nav-${k}`}
                  type="button"
                  className={`nav-item ${navKey === k ? "active" : ""}`}
                  onClick={() => navigate(k)}
                >
                  <Icon name={k} size={17} />
                  <span>{t(`tab.${k}`)}</span>
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>

      <div className="sidebar-footer">
        <Segmented
          small
          value={settings.lang}
          onChange={(lang) => patchSettings({ lang })}
          options={[
            { key: "zh", label: "中文" },
            { key: "en", label: "EN" },
          ]}
        />
        <Segmented
          small
          value={settings.theme}
          onChange={(theme) => patchSettings({ theme })}
          options={[
            { key: "light", label: settings.lang === "zh" ? "浅色" : "Light" },
            { key: "dark", label: settings.lang === "zh" ? "深色" : "Dark" },
          ]}
        />
      </div>
    </aside>
  );
};
