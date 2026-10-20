import { Avatar, AvatarImage } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";

/** The lab's logo beside its name (ADR 0084): a file the bundle ships, round. Nothing without one. */
export function LabLogo({ path, className }: { path: string | null; className?: string }) {
  if (!path) return null;
  return (
    <Avatar className={cn("size-7 bg-white", className)}>
      {/* The name is right beside it: decorative for a screen reader. */}
      <AvatarImage src={`${import.meta.env.BASE_URL}${path}`} alt="" />
    </Avatar>
  );
}
