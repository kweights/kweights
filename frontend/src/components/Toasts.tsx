// Short notifications in the top-right corner.
import { Alert, AlertActionCloseButton, AlertGroup } from "@patternfly/react-core";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

type Variant = "success" | "danger" | "warning" | "info";
interface Toast { id: number; variant: Variant; title: string }
type Notify = (variant: Variant, title: string) => void;

const ToastContext = createContext<Notify>(() => undefined);
let nextId = 1;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const close = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const notify = useCallback<Notify>((variant, title) => {
    const id = nextId++;
    setToasts((t) => [...t.slice(-3), { id, variant, title }]);
    window.setTimeout(() => close(id), variant === "danger" ? 10000 : 6000);
  }, [close]);
  return (
    <ToastContext.Provider value={notify}>
      {children}
      <AlertGroup isToast isLiveRegion>
        {toasts.map((t) => (
          <Alert key={t.id} variant={t.variant} title={t.title}
            actionClose={<AlertActionCloseButton onClose={() => close(t.id)} />} />
        ))}
      </AlertGroup>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
