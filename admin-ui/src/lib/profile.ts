/** «Mi perfil»: the operator's own account (ADR 0085). */

import { request } from "./api";
import { ApiError } from "./types";

export type Profile = {
  username: string;
  display_name: string;
  role: string;
  tenant_display_name: string;
  must_change_password: boolean;
  created_at: string;
};

/** The server's minimum (`app/admin/profile.py`). */
export const PASSWORD_MIN_LENGTH = 10;

export const profileApi = {
  get(signal?: AbortSignal) {
    return request<Profile>("/admin/profile", { signal });
  },
  rename(displayName: string) {
    return request<Profile>("/admin/profile", {
      method: "PATCH",
      body: JSON.stringify({ display_name: displayName }),
    });
  },
  /** The server re-signs this browser's session; every other one of the account ends. */
  changePassword(currentPassword: string, newPassword: string) {
    return request<Profile>("/admin/profile/password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
  },
};

/** The operator-facing reason a password change was refused. */
export function passwordError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.message === "current_password_wrong") return "La contraseña actual no es correcta.";
    if (err.message === "password_unchanged") return "La nueva tiene que ser distinta de la actual.";
    if (err.message === "password_too_short" || err.message === "password_blank") {
      return `La nueva tiene que tener al menos ${PASSWORD_MIN_LENGTH} caracteres.`;
    }
  }
  return "No se pudo cambiar la contraseña. Probá de nuevo en un rato.";
}

export function roleLabel(role: string | null | undefined): string {
  return role === "admin" ? "Administrador" : "Operador";
}
