import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App as AntApp, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import { getTheme } from "./theme";
import { ThemeModeProvider } from "./themeMode";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ThemeModeProvider>
      {(isDark) => (
        <ConfigProvider locale={zhCN} theme={getTheme(isDark)}>
          <AntApp>
            <BrowserRouter>
              <App />
            </BrowserRouter>
          </AntApp>
        </ConfigProvider>
      )}
    </ThemeModeProvider>
  </React.StrictMode>,
);
