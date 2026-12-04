import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { ApiError } from "./api";
import { App } from "./App";
import { ToastHost } from "./ui";
import "./styles.css";

const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 3000, retry: (count, e) => count < 2 && !(e instanceof ApiError && e.status >= 400 && e.status < 500) } },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={client}><BrowserRouter><ToastHost><App /></ToastHost></BrowserRouter></QueryClientProvider>
  </StrictMode>,
);
