import { zodResolver } from '@hookform/resolvers/zod';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';

import { InputField } from '@/components/form/input-field';
import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter,
  DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { Form } from '@/components/ui/form';
import { Separator } from '@/components/ui/separator';
import {
  type ExpenseGroup,
  addGhostMember,
  addGhostMemberSchema,
  type AddGhostMemberForm,
  inviteMember,
  inviteMemberSchema,
  type InviteMemberForm,
} from '@/services/groups';

interface InviteDialogProps {
  group: ExpenseGroup;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** called after a member was added, so the page can refetch */
  onChanged?: () => void;
}

// Invite to group: email invites (real endpoint) and ghost members
// (display name only, no email needed). The pending-invites list is
// hidden until the backend has a list endpoint.
export function InviteDialog({ group, open, onOpenChange, onChanged }: InviteDialogProps) {
  const [sendingInvite, setSendingInvite] = useState(false);
  const [addingGhost, setAddingGhost] = useState(false);

  const inviteForm = useForm<InviteMemberForm>({
    resolver: zodResolver(inviteMemberSchema),
    defaultValues: { email: '' },
  });
  const ghostForm = useForm<AddGhostMemberForm>({
    resolver: zodResolver(addGhostMemberSchema),
    defaultValues: { display_name: '' },
  });

  const onInvite = (values: InviteMemberForm) => {
    setSendingInvite(true);
    inviteMember(group.id, values.email)
      .then(() => {
        inviteForm.reset({ email: '' });
        toast.success(`Invite sent to ${values.email}`);
        onChanged?.();
      })
      .catch(() => toast.error('Could not send the invite. Please try again.'))
      .finally(() => setSendingInvite(false));
  };

  const onAddGhost = (values: AddGhostMemberForm) => {
    setAddingGhost(true);
    addGhostMember(group.id, values.display_name)
      .then(ghost => {
        ghostForm.reset({ display_name: '' });
        toast.success(`Ghost member "${ghost.name}" added`);
        onChanged?.();
      })
      .catch(() => toast.error('Could not add the ghost member. Please try again.'))
      .finally(() => setAddingGhost(false));
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-normal">
            Invite to {group.name}
          </DialogTitle>
          <DialogDescription>
            {group.members.length} members
          </DialogDescription>
        </DialogHeader>

        <Form {...inviteForm}>
          <form onSubmit={inviteForm.handleSubmit(onInvite)} noValidate className="grid gap-3">
            <div className="flex items-start gap-2">
              <div className="flex-1">
                <InputField
                  name="email"
                  control={inviteForm.control}
                  type="email"
                  placeholder="name@example.com"
                />
              </div>
              <Button type="submit" disabled={sendingInvite} className="mt-5">
                Send invite
              </Button>
            </div>
          </form>
        </Form>

        <div className="flex items-center gap-2.5 text-[10px] font-semibold tracking-[0.14em] uppercase text-faint">
          <Separator className="flex-1" />
          or add a ghost member
          <Separator className="flex-1" />
        </div>

        <Form {...ghostForm}>
          <form onSubmit={ghostForm.handleSubmit(onAddGhost)} noValidate className="grid gap-3">
            <div className="flex items-start gap-2">
              <div className="flex-1">
                <InputField
                  name="display_name"
                  control={ghostForm.control}
                  placeholder="Display name only — no email needed"
                />
              </div>
              <Button type="submit" variant="outline" disabled={addingGhost} className="mt-5">
                Add ghost
              </Button>
            </div>
            <p className="font-mono text-[10.5px] text-faint">
              Ghost members show a dashed avatar everywhere and can be swapped for a real account later.
            </p>
          </form>
        </Form>

        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
