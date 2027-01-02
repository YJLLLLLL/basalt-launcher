import React from "react";
import { Sidebar } from "./components/Sidebar";
import { Subbar } from "./components/Subbar";
import { Topbar } from "./components/Topbar";
import { CloseModal, ConfirmModal, ConnectModal, EngineUpdateModal, ToastHost, UpdateModal } from "./components/Ui";
import { AppProvider, useApp } from "./lib/store";
import { BenchmarkPage } from "./pages/BenchmarkPage";
import { ChatPage } from "./pages/ChatPage";
import { DocsPage } from "./pages/DocsPage";
import { EnginePage } from "./pages/EnginePage";
import { HardwarePage } from "./pages/HardwarePage";
import { LibraryPage } from "./pages/LibraryPage";
import { LogsPage } from "./pages/LogsPage";
import { ModelsPage } from "./pages/ModelsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { RequestsPage } from "./pages/RequestsPage";
import { ServicePage } from "./pages/ServicePage";
import { SettingsPage } from "./pages/SettingsPage";
import { SlotsPage } from "./pages/SlotsPage";
import { ToolsPage } from "./pages/ToolsPage";

const ActivePage: React.FC = () => {
  const { tab } = useApp();
  switch (tab) {
    case "ov":
      return <OverviewPage />;
    case "slots":
      return <SlotsPage />;
    case "hw":
      return <HardwarePage />;
    case "eng":
      return <EnginePage />;
    case "models":
      return <ModelsPage />;
    case "lib":
      return <LibraryPage />;
    case "bench":
      return <BenchmarkPage />;
    case "docs":
      return <DocsPage />;
    case "tools":
      return <ToolsPage />;
    case "chat":
      return <ChatPage />;
    case "svc":
      return <ServicePage />;
    case "req":
      return <RequestsPage />;
    case "logs":
      return <LogsPage />;
    case "set":
      return <SettingsPage />;
    default:
      return <OverviewPage />;
  }
};

const Shell: React.FC = () => {
  const { tab } = useApp();
  return (
    <div className="app-root">
      <Topbar />
      <div className="app-body">
        <Sidebar />
        <div className="workspace">
          <Subbar />
          <main className="page-scroll" key={tab}>
            <ActivePage />
          </main>
        </div>
      </div>
      <ConnectModal />
      <UpdateModal />
      <EngineUpdateModal />
      <CloseModal />
      <ConfirmModal />
      <ToastHost />
    </div>
  );
};

export const App: React.FC = () => (
  <AppProvider>
    <Shell />
  </AppProvider>
);

export default App;
