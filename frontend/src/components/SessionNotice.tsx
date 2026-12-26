import { useAuth } from "../context/AuthContext";
import { Alert, Button } from "./ui/controls";

export function SessionNotice() {
  const { sessionError, sessionRetrying, refreshUser } = useAuth();
  if (!sessionError) return null;
  return (
    <div className="session-status" data-testid="session-error">
      <Alert tone="danger">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span>{sessionError}</span>
          <Button
            loading={sessionRetrying}
            onClick={() => void refreshUser()}
          >
            Повторить
          </Button>
        </div>
      </Alert>
    </div>
  );
}
