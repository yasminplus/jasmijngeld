import { cn } from '@/lib/utils';

interface MemberAvatarProps {
  name: string;
  ghost?: boolean;
  className?: string;
}

// initials avatar (first letters of the first two words).
// ghost members (no account) get the dashed variant
export function MemberAvatar({ name, ghost = false, className }: MemberAvatarProps) {
  const initials = name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map(word => word[0])
    .join('')
    .toUpperCase();

  return (
    <span
      className={cn(
        'flex size-7 shrink-0 items-center justify-center rounded-full bg-card-2 text-[10px] font-semibold text-dim',
        ghost && 'border border-dashed border-line-2 bg-transparent',
        className,
      )}
    >
      {initials}
    </span>
  );
}

// overlapping avatar stack used on the group cards
export function AvatarStack({ names, ghosts, className }: {
  names: string[];
  ghosts?: boolean[];
  className?: string;
}) {
  const visible = names.slice(0, 5);
  const extra = names.length - visible.length;
  return (
    <span className={cn('flex', className)}>
      {visible.map((name, index) => (
        <MemberAvatar
          key={`${name}-${index}`}
          name={name}
          ghost={ghosts?.[index]}
          className="-ml-2 rounded-full ring-2 ring-card first:ml-0"
        />
      ))}
      {extra > 0 && (
        <span className="-ml-2 flex size-7 items-center justify-center rounded-full bg-card-2 text-[9px] font-semibold text-dim ring-2 ring-card">
          +{extra}
        </span>
      )}
    </span>
  );
}
