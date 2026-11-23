import json
import logging
from datetime import timedelta

import openai
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.http import FileResponse, Http404
from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework import filters, status
from rest_framework.generics import (
    CreateAPIView, GenericAPIView, ListCreateAPIView, RetrieveAPIView,
    RetrieveUpdateDestroyAPIView, get_object_or_404)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from users.permissions import IsEmailVerified
from .models import (
    ExpenseGroup, GroupExpense, GroupExpenseItem, GroupExpenseShare,
    GroupInvite, GroupMember, Settlement)
from .serializers import (
    ExpenseGroupSerializer, GhostMemberCreateSerializer, GroupExpenseSerializer, 
    GroupInviteSerializer, MemberBalanceSerializer, ReceiptUploadSerializer, 
    SettlementSerializer, TransferSerializer, member_display_name)
from .services import group_balances, read_receipt_with_llm, who_owes_whom
from .tokens import generate_token, hash_token

logger = logging.getLogger(__name__)


class ExpenseGroupView(GenericAPIView):
    permission_classes = (IsAuthenticated, IsEmailVerified)
    serializer_class = ExpenseGroupSerializer
    lookup_field = "id"

    def get_queryset(self):
        # only groups where the user is an active (real) member; others get a 404
        return ExpenseGroup.objects\
                    .filter(members__user=self.request.user, members__status=GroupMember.Status.ACTIVE)\
                    .prefetch_related('members__user')\
                    .order_by('id')


class ExpenseGroupListCreateView(ExpenseGroupView, ListCreateAPIView):
    filter_backends = [filters.OrderingFilter]
    ordering = ['-created_at']

    @transaction.atomic
    def perform_create(self, serializer):
        group = serializer.save(created_by=self.request.user)
        GroupMember.objects.create(group=group, user=self.request.user)


class ExpenseGroupRetrieveView(ExpenseGroupView, RetrieveAPIView):
    pass


class GroupURLView(GenericAPIView):
    """
    base for views scoped to one group via the group_id URL kwarg
    (expense and settlement endpoints). get_group carries the one
    visibility rule shared by all of them: active member of the
    group, else 404.
    """
    permission_classes = (IsAuthenticated, IsEmailVerified)

    def get_group(self):
        """
        helper method for views that need to access the group.
        returns the group from the group_id URL kwarg,
        and raises a 404 if the user isn't an active member
        """
        # same visibility rule as ExpenseGroupView: active member, else 404.
        # The match is on members__user, so a ghost row (user=null) can never
        # satisfy it — every write needs a logged-in User who is an active
        # *real* member, whatever the member rows look like. GhostWriteAccess
        # tests pin this; ghost view tokens must never reach a write.
        return get_object_or_404(
            ExpenseGroup.objects.filter(
                members__user=self.request.user,
                members__status=GroupMember.Status.ACTIVE),
            id=self.kwargs['group_id'])

    def get_serializer_context(self):
        # the serializer needs the group to validate member fields belong to it
        context = super().get_serializer_context()
        context['group'] = self.get_group()
        return context


class GroupExpenseView(GroupURLView):
    serializer_class = GroupExpenseSerializer
    lookup_field = "id"

    def get_queryset(self):
        # prefetch the receipt lines and share rows: every response reads
        # items with participants and shares, and without the prefetch
        # the list pays one query per expense plus one per item or
        # member share (N+1)
        return GroupExpense.objects.filter\
            (group=self.get_group(),
             deleted_at__isnull=True)\
            .prefetch_related('items__participants', 'shares')

    def generate_shares(self, expense, pairs):
        """
        write the GroupExpenseShare rows from a resolved split:
        a list of (member, amount) pairs. 
        Mode resolution (equal/exact) already happens in the
        serializer's validate, which is also where Σ(shares) == amount
        is enforced. At this point, the pairs are already correct, 
        so this never branches on mode and never computes anything.
        """
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=amount)
            for member, amount in pairs)

    def save_items(self, expense, items):
        """
        write the GroupExpenseItem rows from a resolved itemized split's
        'items': validated payload dicts whose participants are already
        validated member instances. The caller deletes the previous rows
        first, mirroring how shares regenerate.
        """
        for item in items:
            row = GroupExpenseItem.objects.create(
                expense=expense, name=item['name'], amount=item['amount'])
            row.participants.set(p['member'] for p in item['participants'])


class GroupExpenseListCreateView(GroupExpenseView, ListCreateAPIView):
    filter_backends = [filters.OrderingFilter]
    ordering = ['-date', '-created_at']

    @transaction.atomic
    def perform_create(self, serializer):
        """
        atomic because the expense and its shares must be created together.
        If creating the shares fails, the expense is rolled back too,
        so we never keep an expense without shares.

        the split arrives already resolved by the serializer's validate:
        {'mode': ..., 'pairs': [(member, amount), ...]}.
        This resolved split is always present on create (otherwise validate
        would raise an error). 
        We pop it because it isn't a GroupExpense field, so that save() 
        would not complain.
        """
        group = self.get_group()
        split = serializer.validated_data.pop('split')
        expense = serializer.save(group=group, logged_by=self.request.user,
                                  split_mode=split['mode'])
        self.generate_shares(expense, split['pairs'])
        if 'items' in split:
            self.save_items(expense, split['items'])


class GroupExpenseRetrieveUpdateDeleteView(GroupExpenseView, RetrieveUpdateDestroyAPIView):
    """
    retrieve, edit (PATCH/PUT) and soft-delete one expense of the group.
    Visibility rule unchanged from the base view: active member, else 404,
    so the "any member can edit" rule comes from get_queryset for free,
    including the rejection of edits to soft-deleted expenses.
    """

    @transaction.atomic
    def perform_update(self, serializer):
        """
        atomic for the same reason as create: the expense and its
        regenerated shares change together or not at all.

        the serializer resolved the split policy: validated_data carries
        'split' exactly when something about the split changed — a split
        payload was sent, or the amount changed on an EQUAL expense.
        Absent means "shares untouched" (e.g. a description-only edit),
        and split_mode is written only when a split is present, so the
        column can never drift from the rows. When present, shares are
        regenerated from scratch: delete every row, then generate_shares()
        the new pairs — never update rows in place, an edited participants
        list must not leave orphans. logged_by stays the original creator.
        """
        split = serializer.validated_data.pop('split', None)
        if split:
            expense = serializer.save(split_mode=split['mode'])
            expense.shares.all().delete()
            self.generate_shares(expense, split['pairs'])
            # items regenerate like shares: a split without 'items'
            # (e.g. a mode switch away from ITEMIZED) drops the receipt
            expense.items.all().delete()
            if 'items' in split:
                self.save_items(expense, split['items'])
        else:
            serializer.save()

    def perform_destroy(self, instance):
        """
        soft delete:
        set deleted_at (timezone.now()), keep the row and its shares.
        The list view, group_balances and who_owes_whom already 
        filter on deleted_at.
        Leaving the shares in place keeps the delete reversible. 
        Return 204 like a normal destroy.
        """
        instance.deleted_at = timezone.now()
        instance.save(update_fields=['deleted_at'])


class ReceiptView(GroupExpenseView):
    """
    upload, download and remove the receipt image of one group expense.
    Access and 404 semantics are inherited: active real member of the
    expense's group, and get_queryset excludes soft-deleted expenses,
    so all three verbs 404 on them. The file is only ever served through
    this view, never from MEDIA_URL: receipts are private group data.
    """

    serializer_class = ReceiptUploadSerializer

    def get_queryset(self):
        # one expense, no receipt lines to read: skip the items prefetch
        return GroupExpense.objects.filter(
            group=self.get_group(),
            deleted_at__isnull=True)

    def post(self, request, *args, **kwargs):
        """
        The new file is written and the row updated before the
        old file is deleted, so a failed save leaves the old receipt
        untouched.
        """
        expense = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        file = serializer.validated_data['file']
        old = expense.receipt.name if expense.receipt else None
        expense.receipt.save(file.name, file)
        if old:
            expense.receipt.storage.delete(old)
        return Response(status=status.HTTP_201_CREATED)

    def get(self, request, *args, **kwargs):
        expense = self.get_object()
        if not expense.receipt:
            raise Http404
        try:
            return FileResponse(expense.receipt.open('rb'))
        except FileNotFoundError:
            # the field is set but the file is gone (removed on disk
            # behind Django's back): same answer as no receipt, never a 500
            raise Http404

    def delete(self, request, *args, **kwargs):
        expense = self.get_object()
        if not expense.receipt:
            raise Http404
        expense.receipt.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def classify_upstream_error(exc: Exception) -> str:
    """
    label an OpenAI SDK exception for the log; mirrors
    ParseExpenseTextView.classify_upstream in the expenses app
    """
    if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError)):
        return "transient_network"
    if isinstance(exc, openai.RateLimitError):
        return "rate_limited"
    if isinstance(exc, openai.InternalServerError):
        return "upstream_5xx"
    if isinstance(exc, openai.AuthenticationError):
        return "bad_key"
    if isinstance(exc, openai.BadRequestError):
        return "bad_request_bug"
    if isinstance(exc, openai.OpenAIError):
        return "OpenAIError"
    return "unknown"


class ReceiptReadView(GroupExpenseView):
    """
    POST: read the expense's stored receipt image with the vision model
    and return the itemized prefill (items, tax, service, recomputed
    total). Pure read of the image: the model never assigns
    participants and nothing is saved — submitting the prefill is a
    normal ITEMIZED split through the Σ validator. Cost-bearing, so it
    carries its own throttle scope; 404 semantics as on ReceiptView.
    """

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'receipt_read'

    def post(self, request, *args, **kwargs):
        expense = self.get_object()
        if not expense.receipt:
            raise Http404
        try:
            prefill = read_receipt_with_llm(expense)
        except openai.OpenAIError as e:
            logger.error(e)
            logger.error("Receipt read failed, kind=%s", classify_upstream_error(e))
            return Response({'error': 'AI service unavailable'},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except FileNotFoundError:
            # field set but the file is gone: same answer as no receipt
            raise Http404
        except (json.JSONDecodeError, ValueError):
            return Response({'error': 'Failed to parse AI response'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response(prefill)


class SettlementListCreateView(GroupURLView, ListCreateAPIView):
    """
    list a group's settlements and record a payment between two of its
    members. Visibility comes from GroupURLView's get_group, and
    from_member/to_member are GroupMemberFields, so they must be active
    members of this group, validated for free.
    """
    serializer_class = SettlementSerializer

    def get_queryset(self):
        return Settlement.objects.filter(
            group=self.get_group(), deleted_at__isnull=True)\
            .order_by('-date', '-created_at')

    def perform_create(self, serializer):
        group = self.get_group()
        serializer.save(
            group=group, logged_by=self.request.user,
            currency=serializer.validated_data.get('currency') or group.currency)


class GroupBalancesView(GroupURLView):
    """
    GET groups/<gid>/balances/: 
    every member's net balance, per currency, computed by group_balances(). 
    One row per member of the group (any status, ghosts included), 
    sorted by member id; a member with no activity gets an empty balances list.
    Currencies within a row are sorted by code and never combined. 
    Positive amount: the member is owed; negative: owes. Read-only, no body.
    """

    def get(self, request, *args, **kwargs):
        group = self.get_group()
        balances = group_balances(group)
        rows = [{
            'member': member.id,
            'name': member_display_name(member),
            'balances': [{'currency': currency, 'amount': amount}
                         for currency, amount in sorted(balances[member.id].items())],
        } for member in sorted(group.members.all(), key=lambda m: m.id)]
        return Response(MemberBalanceSerializer(rows, many=True).data)


class SettleUpView(GroupURLView):
    """
    GET groups/<gid>/settle-up/: the suggested payments that zero the
    group, who_owes_whom() over group_balances(). Greedy largest-first,
    currencies settled independently; [] when already settled. Amounts
    are what to pay, never balance deltas. Read-only, no body.
    """

    def get(self, request, *args, **kwargs):
        transfers = who_owes_whom(group_balances(self.get_group()))
        return Response(TransferSerializer(transfers, many=True).data)


class GroupLeaveView(GroupURLView):
    """
    leave a group: POST groups/<gid>/leave/, no body.

    The shared visibility rule is also the target lookup: 
    get_group() matches the caller's own active member row 
    (unique_group_user guarantees exactly one), so nobody can leave 
    for anyone else, and a ghost row (user=null) can never match. 
    Blocked with 400 while any per-currency balance is non-zero, 
    settlements included; 204 on success. 
    Unlike accept-invite there is no new information to convey.

    Leaving as the last active real member archives the group: nobody 
    can pass get_group() anymore, so archived_at marks the invariant 
    "zero active real members". Ghosts view tokens keep serving.
    """

    def post(self, request, *args, **kwargs):
        group = self.get_group()
        member = group.members.get(user=request.user)
        # read-time check, not a lock: an expense logged in the same
        # instant can slip past — the Σ=0 invariant doesn't depend on
        # member status, so a LEFT member's history just keeps counting
        outstanding = {currency: amount
                       for currency, amount in group_balances(group)[member.id].items()
                       if amount != 0}
        if outstanding:
            return Response(
                {'detail': 'cannot leave with an outstanding balance',
                 'balances': outstanding},
                status=status.HTTP_400_BAD_REQUEST)
        member.status = GroupMember.Status.LEFT
        member.left_at = timezone.now()
        member.save(update_fields=['status', 'left_at'])
        # the leaver is already LEFT, so this counts everyone else;
        # same read-time tolerance as the guard above
        if not group.members.filter(
                user__isnull=False, status=GroupMember.Status.ACTIVE).exists():
            group.archived_at = timezone.now()
            group.save(update_fields=['archived_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)


class GhostMemberCreateView(GroupURLView, CreateAPIView):
    """
    add a ghost member to the group: {"display_name": "Mom"}.
    display-name-only input; user stays null and the group comes from
    the URL, never the payload. Access is the shared visibility rule —
    logged-in, verified, active real member, else 404 — which a ghost
    row can never satisfy, since get_group matches on members__user.
    Raises 400 on a blank or per-group duplicate display name.
    """
    serializer_class = GhostMemberCreateSerializer

    def perform_create(self, serializer):
        # user=None is explicit defense: ghosts are the only thing
        # this endpoint can ever create
        serializer.save(group=self.get_group(), user=None)


class ViewTokenGenerateView(GroupURLView):
    """
    mint (or rotate) a ghost member's view-only link token:
    POST groups/<gid>/members/<id>/view-token/, no body.

    Access is the shared visibility rule: 
    logged-in, verified, active real member of the group, else 404. 
    The target must be an active ghost of the same group (400 otherwise).
    View links are the ghost access path.

    Only the hash is stored. The raw token appears exactly once, in
    this response, and is unrecoverable afterwards. Every call mints
    a fresh token and overwrites the hash, so at most one token per
    member works, which makes re-POSTing both rotation and revocation.
    """

    def post(self, request, *args, **kwargs):
        # scoped to the URL's group, so a member id from another group
        # is simply not found
        member = get_object_or_404(self.get_group().members, id=kwargs['member_id'])
        if not (member.is_ghost and member.status == GroupMember.Status.ACTIVE):
            return Response({'detail': 'view tokens exist only for active ghost members.'},
                            status=status.HTTP_400_BAD_REQUEST)
        raw, token_hash = generate_token()
        now = timezone.now()
        member.view_token_hash = token_hash
        member.view_token_created_at = now
        member.save(update_fields=['view_token_hash', 'view_token_created_at'])
        return Response({'token': raw, 'created_at': now},
                        status=status.HTTP_201_CREATED)


class GhostGroupView(APIView):
    """
    the ghost's read-only window into their one group:
    GET /split/view/<token>/

    Standalone on purpose: not a GroupURLView subclass, no input
    serializer, and only provides get(). 
    
    The token is the credential (AllowAny), rate-limited under its own
    scope because the link is anonymous and shareable. 
    Invalid, rotated-away, or non-active-ghost token: 404, indistinguishable.
    The response must not reveal whether the group even exists.

    Snapshot: viewer, group (members ride along), expenses,
    settlements, balances, transfers — the full group, not the ghost's
    slice. The token scopes the group; relevance is the frontend's
    job, via viewer. Archived groups (last member left) still serve:
    the token outlives the group's active membership, on purpose.
    """
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = 'view_token'

    def get(self, request, token):
        ghost = get_object_or_404(
            GroupMember.objects.select_related('group'),
            user__isnull=True,
            status=GroupMember.Status.ACTIVE,
            view_token_hash=hash_token(token))
        group = ghost.group

        expenses = group.expenses.filter(deleted_at__isnull=True).prefetch_related('items__participants')
        settlements = group.settlements.filter(deleted_at__isnull=True)
        balances = group_balances(group)

        return Response({
            'viewer': ghost.id,
            'group': ExpenseGroupSerializer(group).data,
            'expenses': GroupExpenseSerializer(expenses, many=True).data,
            'settlements': SettlementSerializer(settlements, many=True).data,
            'balances': balances,
            'transfers': TransferSerializer(who_owes_whom(balances), many=True).data
        })


def send_invite_email(invite, token):
    """
    render and send the invite mail to invite.email; a mail outage
    is logged, not raised because the invite row is already recorded.
    """
    url = '{fe_url}/invite/{token}'.format(fe_url=settings.FRONTEND_URL, token=token)
    logger.info('invite mail sent for group %s to %s',
                invite.group_id, invite.email)
    context = {
        'group': invite.group,
        'inviter': invite.invited_by,
        'url': url,
        'expiration': f"{settings.INVITE_TIMEOUT // 86400} days",
    }
    try:
        send_mail(settings.INVITE_EMAIL_SUBJECT,
                  render_to_string('invite.txt', context),
                  settings.DEFAULT_FROM_EMAIL,
                  [invite.email],
                  fail_silently=not settings.DEBUG,
                  html_message=render_to_string('invite.html', context))
    except Exception as e:
        logger.error(e)


class GroupInviteView(GroupURLView):
    """
    invite a real user to the group: POST groups/<gid>/invites/,
    {"email": "mom@example.com"}.

    Access is the shared GroupURLView rule. The mailed link is the
    whole credential — see GroupInvite. Re-inviting a pending email
    rotates, so the previous link dies. The raw token appears
    exactly once, in this response. Throttled because it sends mail.
    """
    serializer_class = GroupInviteSerializer
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = 'invite'

    def post(self, request, *args, **kwargs):
        group = self.get_group()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']

        raw, token_hash = generate_token()
        expires_at = timezone.now() + timedelta(seconds=settings.INVITE_TIMEOUT)
        # rotate-or-create: a lost insert race (same email invited at the
        # same moment) is a 500 from unique_group_email_pending; the retry
        # then lands here and rotates
        invite = GroupInvite.objects.filter(
            group=group, email__iexact=email, accepted_at__isnull=True).first()
        if invite:
            invite.token_hash = token_hash
            invite.expires_at = expires_at
            invite.save(update_fields=['token_hash', 'expires_at'])
        else:
            invite = GroupInvite.objects.create(
                group=group, email=email, invited_by=request.user,
                token_hash=token_hash, expires_at=expires_at)

        send_invite_email(invite, raw)
        return Response({'token': raw, 'expires_at': expires_at},
                        status=status.HTTP_201_CREATED)


class AcceptInvitationView(APIView):
    """
    accept a group invite: POST invites/<token>/accept, no body.

    Logged-in and email-verified; the token is the credential.
    Whoever holds a valid link joins, with no relation to the
    invited email required (see GroupInvite). Unknown token → 404;
    used or expired invite → 410 — distinguishable from a garbage
    token on purpose, so an honest holder knows to ask for a
    re-invite.

    One transaction decides the member outcome: no row → create;
    LEFT row → reactivate the same row (join date and history stay
    continuous); already active → idempotent success. Every success
    consumes the invite and revives a group archived by
    last-member-leave; the response carries the group id, enough
    for the frontend to redirect into the group.
    """

    permission_classes = (IsAuthenticated, IsEmailVerified)

    def post(self, request, token):
        invite = get_object_or_404(GroupInvite, token_hash=hash_token(token))
        if invite.accepted_at is not None:
            return Response({'detail': 'invite already used'}, status=status.HTTP_410_GONE)
        if invite.expires_at <= timezone.now():
            return Response({'detail': 'invite expired'}, status=status.HTTP_410_GONE)

        with transaction.atomic():
            # update GroupInvite
            invite.accepted_at = timezone.now()
            invite.save(update_fields=['accepted_at'])
            
            # check if rejoining
            member = GroupMember.objects.filter(
                group=invite.group,user=request.user).first()
            if not member:
                # insert a new GroupMember
                member = GroupMember.objects.create(
                    group=invite.group, user=request.user)
            elif member.status == GroupMember.Status.LEFT:
                member.left_at = None
                member.status = GroupMember.Status.ACTIVE
                member.save(update_fields=['left_at', 'status'])

            # a group archived by last-member-leave comes back to life
            # here: a still-pending invite is the only path back into 
            # the group, as minting new ones needs an active member. 
            # Keeps the invariant: archived_at set ⟺ zero active real members
            if invite.group.archived_at:
                invite.group.archived_at = None
                invite.group.save(update_fields=['archived_at'])
        
        return Response({'group': invite.group_id})