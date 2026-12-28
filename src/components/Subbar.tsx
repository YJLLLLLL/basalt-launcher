import React from "react";
import { NAV_TABS, useApp } from "../lib/store";
import { Segmented } from "./Ui";

export const Subbar: React.FC = () => {
  const { navKey, tab, navigate, t } = useApp();
  const subs = NAV_TABS[navKey];
  if (!subs || subs.length <= 1) return null;

  return (
    <div className="subbar">
      <Segmented
        value={tab}
        onChange={(next) => navigate(navKey, next)}
        options={subs.map((k) => ({ key: k, label: t(`sub.${k}`) }))}
      />
    </div>
  );
};
