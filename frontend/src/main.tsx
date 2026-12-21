import { StrictMode, lazy, Suspense } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { LegalViewer } from "./components/LegalViewer";
import { CheckoutPage } from "./components/CheckoutPage";

// Ленивая загрузка основного приложения конструктора,
// чтобы страницы оплаты (/checkout) и оферты (/legal) открывались мгновенно
const App = lazy(() => import("./App.tsx"));
const AlertProvider = lazy(() =>
  import("./components/AlertProvider").then((m) => ({ default: m.AlertProvider }))
);
const AppStateProvider = lazy(() =>
  import("./providers/AppStateProvider").then((m) => ({ default: m.AppStateProvider }))
);

const isLegalRoute =
  window.location.pathname.startsWith("/legal") ||
  window.location.pathname.startsWith("/offer");
const isCheckoutRoute = window.location.pathname.startsWith("/checkout/");

if (isCheckoutRoute) {
  document.documentElement.classList.add("checkout-scroll-enabled");
  document.body.classList.add("checkout-scroll-enabled");
  document.getElementById("root")?.classList.add("checkout-scroll-enabled");
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      {isLegalRoute ? (
        <LegalViewer />
      ) : isCheckoutRoute ? (
        <CheckoutPage />
      ) : (
        // index.html keeps the startup screen visible until React renders real content.
        <Suspense fallback={null}>
          <AlertProvider>
            <AppStateProvider>
              <App />
            </AppStateProvider>
          </AlertProvider>
        </Suspense>
      )}
    </ErrorBoundary>
  </StrictMode>,
);
