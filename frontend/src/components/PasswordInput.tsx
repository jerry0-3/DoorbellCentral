import { InputHTMLAttributes, useState } from "react";
import { Eye, EyeOff } from "lucide-react";

interface PasswordInputProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  id?: string;
}

/** Reusable password input field with an accessible show/hide plaintext toggle button. */
export function PasswordInput(props: PasswordInputProps) {
  const [visible, setVisible] = useState(false);

  return (
    <div className="password-input-wrap">
      <input
        {...props}
        type={visible ? "text" : "password"}
        className="password-input-field"
      />
      <button
        type="button"
        className="password-eye-btn"
        aria-label={visible ? "Ukryj hasło" : "Pokaż hasło"}
        title={visible ? "Ukryj hasło" : "Pokaż hasło"}
        onClick={() => setVisible((v) => !v)}
      >
        {visible ? <EyeOff size={16} /> : <Eye size={16} />}
      </button>
    </div>
  );
}
