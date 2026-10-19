import { useId, useState, type FormEvent } from "react";
import { CircleAlertIcon, EyeIcon, EyeOffIcon } from "lucide-react";

import { PASSWORD_MIN_LENGTH, passwordError, profileApi, type Profile } from "../lib/profile";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Spinner } from "@/components/ui/spinner";

type Props = {
  /** For password managers: which account this new password belongs to. */
  username: string;
  submitLabel: string;
  /** «Contraseña temporal» when an admin issued it. */
  currentLabel?: string;
  onChanged: (profile: Profile) => void;
};

/** Current and new password, each with an eye; no «repeat it» field — the eye checks what was typed. */
export function PasswordForm({ username, submitLabel, currentLabel = "Contraseña actual", onChanged }: Props) {
  const id = useId();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNext, setShowNext] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!current || next.length < PASSWORD_MIN_LENGTH) return;
    setBusy(true);
    setError(null);
    try {
      const profile = await profileApi.changePassword(current, next);
      setCurrent("");
      setNext("");
      onChanged(profile);
    } catch (err) {
      setError(passwordError(err));
    } finally {
      setBusy(false);
    }
  };

  const currentId = `${id}-current-password`;
  const nextId = `${id}-new-password`;

  return (
    <form onSubmit={submit}>
      {/* Lets a password manager file the new password under the right account. */}
      <input type="text" name="username" autoComplete="username" value={username} readOnly hidden />
      <FieldGroup className="gap-5">
        <Field>
          <FieldLabel htmlFor={currentId}>{currentLabel}</FieldLabel>
          <InputGroup>
            <InputGroupInput
              id={currentId}
              name="current-password"
              type={showCurrent ? "text" : "password"}
              autoComplete="current-password"
              required
              value={current}
              onChange={(event) => setCurrent(event.target.value)}
            />
            <InputGroupAddon align="inline-end">
              <InputGroupButton
                size="icon-xs"
                aria-label={showCurrent ? "Ocultar contraseña" : "Mostrar contraseña"}
                aria-pressed={showCurrent}
                aria-controls={currentId}
                onClick={() => setShowCurrent((visible) => !visible)}
              >
                {showCurrent ? <EyeOffIcon /> : <EyeIcon />}
              </InputGroupButton>
            </InputGroupAddon>
          </InputGroup>
        </Field>
        <Field>
          <FieldLabel htmlFor={nextId}>Contraseña nueva</FieldLabel>
          <InputGroup>
            <InputGroupInput
              id={nextId}
              name="new-password"
              type={showNext ? "text" : "password"}
              autoComplete="new-password"
              minLength={PASSWORD_MIN_LENGTH}
              required
              aria-describedby={`${nextId}-hint`}
              value={next}
              onChange={(event) => setNext(event.target.value)}
            />
            <InputGroupAddon align="inline-end">
              <InputGroupButton
                size="icon-xs"
                aria-label={showNext ? "Ocultar contraseña" : "Mostrar contraseña"}
                aria-pressed={showNext}
                aria-controls={nextId}
                onClick={() => setShowNext((visible) => !visible)}
              >
                {showNext ? <EyeOffIcon /> : <EyeIcon />}
              </InputGroupButton>
            </InputGroupAddon>
          </InputGroup>
          <FieldDescription id={`${nextId}-hint`}>Al menos {PASSWORD_MIN_LENGTH} caracteres.</FieldDescription>
        </Field>
        {error ? (
          <Alert variant="destructive">
            <CircleAlertIcon />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        <div>
          <Button type="submit" disabled={busy}>
            {busy ? <Spinner data-icon="inline-start" aria-hidden /> : null}
            {submitLabel}
          </Button>
        </div>
      </FieldGroup>
    </form>
  );
}
