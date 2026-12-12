import { z } from "zod";

/** Mirrors NewPassword in app/schemas/auth.py: 8–128 chars with a letter and a digit. */
export const newPassword = z
  .string()
  .min(8, "At least 8 characters.")
  .max(128, "At most 128 characters.")
  .refine((v) => /\p{L}/u.test(v) && /\d/.test(v), "Use at least one letter and one digit.");
