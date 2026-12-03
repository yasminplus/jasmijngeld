from decimal import Decimal

from django.core.validators import FileExtensionValidator

from rest_framework import serializers

from expenses.models import ExpenseCategory
from .models import ExpenseGroup, GroupExpense, GroupInvite, GroupMember, Settlement
from .services import itemized_shares, split_equal


# the receipt breakdown is 0 on every split mode other than itemized
ZERO = Decimal('0.00')


def member_display_name(member) -> str:
    """a GroupMember's display name: ghost display_name, else the user's
    full name, else their email -- the one name rule, shared by
    GroupMemberSerializer and the balances endpoint"""
    if member.display_name:
        return member.display_name
    return member.user.full_name.strip() or member.user.email


class GroupMemberSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    is_ghost = serializers.BooleanField(read_only=True)

    def get_name(self, obj):
        return member_display_name(obj)

    class Meta:
        model = GroupMember
        fields = ['id', 'user', 'name', 'display_name', 'is_ghost', 'status', 'joined_at', 'left_at']
        read_only_fields = fields


class ExpenseGroupSerializer(serializers.ModelSerializer):
    members = GroupMemberSerializer(many=True, read_only=True)

    class Meta:
        model = ExpenseGroup
        fields = ['id', 'name', 'currency', 'created_by', 'created_at', 'archived_at', 'members']
        read_only_fields = ['created_by', 'created_at', 'archived_at']


class GroupMemberField(serializers.PrimaryKeyRelatedField):
    """Accepts only active members of the group in the serializer context."""
    default_error_messages = {'does_not_exist': 'Not an active member of this group.'}

    def get_queryset(self):
        return GroupMember.objects.filter(
            group=self.context['group'], status=GroupMember.Status.ACTIVE)


class ExactShareSerializer(serializers.Serializer):
    """one member's exact amount: {"member": 7, "amount": "37.50"}"""
    member = GroupMemberField()
    amount = serializers.DecimalField(
        min_value=Decimal('0.01'), max_digits=14, decimal_places=2)


class ItemParticipantSerializer(serializers.Serializer):
    member = GroupMemberField()
    weight = serializers.DecimalField(
        max_digits=12, decimal_places=6, required=False, default=Decimal(1))

    def validate_weight(self, value):
        if value <= 0:
            raise serializers.ValidationError("weight must be positive")
        return value

class ItemSerializer(serializers.Serializer):
    """
    one item in an itemized split: { 
        "name": "Nasi goreng", 
        "amount": "37.50", 
        "participants": [{"member": 7, "weight": 1}]
    }
    """
    name = serializers.CharField(max_length=100)
    amount = serializers.DecimalField(
        min_value=Decimal('0.01'), max_digits=14, decimal_places=2)
    participants = ItemParticipantSerializer(many=True, allow_empty=False)

    def validate(self, attrs):
        if len(attrs['participants']) != len(set(p['member'] for p in attrs['participants'])):
            raise serializers.ValidationError("duplicate members in item participants")
        return attrs

class SplitSerializer(serializers.Serializer):
    """
    the write-only split payload of a group expense:

        {"mode": "EQUAL", "participants": [7, 8, 9]}
        {"mode": "EXACT", "shares": [{"member": 7, "amount": "37.50"}, ...]}
        {"mode": "ITEMIZED", 
            "items": [{"name": "Nasi goreng", "amount": "37.50", 
                "participants": [{"member": 7, "weight": 2}] }, ...], 
            "tax": "3.75", "service": "1.50"}

    tax and service are itemized-only and required there (send "0.00" when
    the receipt has none); each mode rejects the other modes' fields.
    """
    mode = serializers.ChoiceField(choices=GroupExpense.SplitMode.choices)
    participants = GroupMemberField(many=True, allow_empty=False, required=False)
    shares = ExactShareSerializer(many=True, allow_empty=False, required=False)
    items = ItemSerializer(many=True, allow_empty=False, required=False)
    tax = serializers.DecimalField(min_value=Decimal('0.00'), max_digits=14, decimal_places=2, required=False)
    service = serializers.DecimalField(min_value=Decimal('0.00'), max_digits=14, decimal_places=2, required=False)

    def validate(self, attrs):
        """mode/field pairing and duplicate checks, per the contract above"""
        if attrs['mode'] == GroupExpense.SplitMode.EQUAL:
            if 'shares' in attrs:
                raise serializers.ValidationError("equal mode rejects shares")
            if 'items' in attrs or 'tax' in attrs or 'service' in attrs:
                raise serializers.ValidationError("equal mode rejects items, tax, and service")
            if 'participants' not in attrs:
                raise serializers.ValidationError("equal mode requires participants")
            
            if len(attrs['participants']) != len(set(attrs['participants'])):
                raise serializers.ValidationError("duplicate members in participants")
            
        elif attrs['mode'] == GroupExpense.SplitMode.EXACT:
            if 'participants' in attrs:
                raise serializers.ValidationError("exact mode rejects participants")
            if 'items' in attrs or 'tax' in attrs or 'service' in attrs:
                raise serializers.ValidationError("exact mode rejects items, tax, and service")
            if 'shares' not in attrs:
                raise serializers.ValidationError("exact mode requires shares")

            if len(attrs['shares']) != len(set(s['member'] for s in attrs['shares'])):
                raise serializers.ValidationError("duplicate members in shares")

        elif attrs['mode'] == GroupExpense.SplitMode.ITEMIZED:
            if 'shares' in attrs:
                raise serializers.ValidationError("itemized mode rejects shares")
            if 'participants' in attrs:
                raise serializers.ValidationError("itemized mode rejects participants")
            if 'items' not in attrs:
                raise serializers.ValidationError("itemized mode requires items")
            if 'tax' not in attrs or 'service' not in attrs:
                raise serializers.ValidationError(
                    "itemized mode requires tax and service")
        
        return attrs


class ItemReadSerializer(serializers.Serializer):
    """one stored receipt line as it is on read: name, amount and
    participant member ids (weights are transient, never stored)"""
    name = serializers.CharField(read_only=True)
    amount = serializers.DecimalField(read_only=True, max_digits=14, decimal_places=2)
    participants = serializers.PrimaryKeyRelatedField(many=True, read_only=True)


class ShareReadSerializer(serializers.Serializer):
    """one stored share row as it is on read: 
    member id and that member's amount; Σ share == the expense's amount, 
    rows in member-id order"""
    member = serializers.PrimaryKeyRelatedField(read_only=True)
    share = serializers.DecimalField(read_only=True, max_digits=14, decimal_places=2)


class GroupExpenseSerializer(serializers.ModelSerializer):
    payer = GroupMemberField()
    split = SplitSerializer(write_only=True, required=False)
    # by name, like ExpenseSerializer; ExpenseCategory.name isn't unique yet (planned for develop)
    category = serializers.SlugRelatedField(
        queryset=ExpenseCategory.objects.all(), slug_field='name',
        required=False, allow_null=True)
    items = ItemReadSerializer(many=True, read_only=True)
    shares = ShareReadSerializer(many=True, read_only=True)

    class Meta:
        model = GroupExpense
        fields = ['id', 'group', 'amount', 'currency', 'date', 'description',
                  'category', 'payer', 'split_mode', 'split', 'items', 'shares',
                  'tax', 'service',
                  'logged_by', 'created_at', 'updated_at']
        # split_mode is read-only: the view writes it from split's mode,
        # it's never accepted as a bare field. tax/service are set by
        # validate(), so they stay read-only here too
        read_only_fields = ['group', 'split_mode', 'tax', 'service',
                            'logged_by', 'created_at', 'updated_at']
        extra_kwargs = {
            # optional: GroupExpense.save() falls back to the group's currency
            'currency': {'required': False},
            'amount': {'min_value': Decimal('0.01')},
        }

    def validate(self, attrs):
        """
        all cross-field policy lives here:

        - create requires a split; PATCH may omit it
        - exact: Σ shares == amount to the cent, where amount comes from
          attrs, or from the instance when PATCH omits it — off by a cent
          is a 400
        - itemized: Σ items + tax + service == amount, same 400 (the
          resolved pairs sum to exactly that receipt total)
        - a PATCH that changes amount without a split on an EXACT or
          ITEMIZED expense is a 400: the stored split can't be trusted
          to still sum
        - last, normalize: attrs['split'] is replaced by
              {'mode': ..., 'pairs': [(member, amount), ...]}
          and attrs['tax']/attrs['service'] carry the receipt breakdown:
          0 for equal/exact, the submitted values for itemized. The view
          never branches on mode:
            equal -> members sorted by id, shares from split_equal
            exact -> the given shares, as-is
            itemized -> itemized_shares over the items; the validated
              items ride along as 'items' for the view to persist as
              GroupExpenseItem rows (weights are transient, never stored)
          on PATCH, if amount changes on an EQUAL expense and split is omitted, 
          the current members are re-split by the new amount;
          on PATCH that sends neither amount nor split, the current split 
          is preserved (no-op).
        """

        # on POST/create, make sure split is present; on PATCH, it's optional
        if self.instance is None and 'split' not in attrs:
            raise serializers.ValidationError("create requires a split")

        amount = attrs.get('amount', self.instance.amount if self.instance else None)

        # for EXACT, the sum of shares must equal the amount to the cent
        if 'split' in attrs and attrs['split']['mode'] == GroupExpense.SplitMode.EXACT:
            sum_shares = sum(s['amount'] for s in attrs['split']['shares'])
            if sum_shares != amount:
                raise serializers.ValidationError(
                    f"sum of shares {sum_shares} != amount {amount}")

        if self.instance and 'amount' in attrs and attrs['amount'] != self.instance.amount \
                and 'split' not in attrs\
                and self.instance.split_mode in (GroupExpense.SplitMode.EXACT,
                                                 GroupExpense.SplitMode.ITEMIZED):
            raise serializers.ValidationError(
                "amount can only change together with its split on an "
                "exact or itemized expense")

        breakdown = (ZERO, ZERO)
        if 'split' in attrs:
            split = attrs.pop('split')
            mode = split['mode']
            if mode == GroupExpense.SplitMode.EQUAL:
                members = sorted(split['participants'], key=lambda m: m.id)
                shares = split_equal(amount, len(members))
                attrs['split'] = {'mode': mode, 'pairs': list(zip(members, shares))}
            elif mode == GroupExpense.SplitMode.EXACT:
                pairs = [(s['member'], s['amount']) for s in split['shares']]
                attrs['split'] = {'mode': mode, 'pairs': pairs}
            elif mode == GroupExpense.SplitMode.ITEMIZED:
                # itemized_shares works on member ids: convert the validated
                # payload to [(amount, [(member_id, weight), ...]), ...],
                # then map the ids in the result back to instances for
                # the pairs contract. .get, not [:]: on a partial PATCH
                # omitted fields raise SkipField, so defaults never land
                # in validated_data
                members_by_id = {p['member'].id: p['member']
                                 for item in split['items']
                                 for p in item['participants']}
                shares = itemized_shares(
                    [(item['amount'],
                      [(p['member'].id, p.get('weight', Decimal(1))) for p in item['participants']])
                     for item in split['items']],
                    split['tax'],
                    split['service'])
                total = sum(shares.values())
                if total != amount:
                    raise serializers.ValidationError(
                        f"sum of shares {total} != amount {amount}")
                attrs['split'] = {'mode': mode,
                                  'pairs': [(members_by_id[member_id], share)
                                            for member_id, share in shares.items()],
                                  'items': split['items']}
                breakdown = (split['tax'], split['service'])
            
        elif 'amount' in attrs and self.instance and attrs['amount'] != self.instance.amount \
            and self.instance.split_mode == GroupExpense.SplitMode.EQUAL:
            # PATCH: amount changed, split omitted, EQUAL: re-split the current members
            members = sorted([share.member for share in self.instance.shares.all()], key=lambda m: m.id)
            if not members:
                # only reachable if the expense somehow lost all its share rows
                raise serializers.ValidationError("expense has no shares to re-split")
            shares = split_equal(attrs['amount'], len(members))
            attrs['split'] = {
                'mode': GroupExpense.SplitMode.EQUAL, 
                'pairs': list(zip(members, shares))}

        # set once, so every mode (and the amount-only re-split) carries the
        # breakdown and the view never has to guess
        if 'split' in attrs:
            attrs['tax'], attrs['service'] = breakdown

        return attrs


class ReceiptUploadSerializer(serializers.Serializer):
    # allow_empty_file=False rejects 0-byte uploads: an empty receipt
    # image is broken data, not a receipt. Stated explicitly although it
    # is DRF's default, so the contract is in the code, not the library.
    file = serializers.FileField(allow_empty_file=False, validators=[
        FileExtensionValidator(allowed_extensions=['jpg', 'jpeg', 'png', 'webp'])])

    def validate_file(self, value):
        if value.size > 8 * 1024 * 1024:
            raise serializers.ValidationError(
                "file is larger than 8MB"
            )
        return value


class SettlementSerializer(serializers.ModelSerializer):
    from_member = GroupMemberField()
    to_member = GroupMemberField()

    class Meta:
        model = Settlement
        fields = ['id', 'group', 'from_member', 'to_member',
                  'amount', 'currency', 'date', 'note', 'logged_by', 'created_at']
        read_only_fields = ['group', 'logged_by', 'created_at']
        extra_kwargs = {
            # optional: perform_create falls back to the group's currency
            'currency': {'required': False},
            'amount': {'min_value': Decimal('0.01')},
        }

    def validate(self, attrs):
        # same rule as the DB's settlement_members_differ constraint, but as a
        # clean 400 instead of an IntegrityError 500
        if attrs.get('from_member') == attrs.get('to_member'):
            raise serializers.ValidationError("from_member and to_member must differ.")
        return attrs


class GhostMemberCreateSerializer(serializers.ModelSerializer):
    """
    create-input for a ghost member: {"display_name": "Mom"}.
    display_name is the only writable field; group comes from the URL
    and user stays null. The response is GroupMemberSerializer's shape
    (to_representation), so a created member reads like any other member.
    Raises 400 on a blank or per-group duplicate display name.
    """
    display_name = serializers.CharField(max_length=100)

    class Meta:
        model = GroupMember
        fields = ['display_name']

    def validate_display_name(self, value):
        # same rule as the DB's unique_group_ghost_display_name constraint,
        # but as a clean 400 instead of an IntegrityError 500. Per group,
        # ghosts only: the same name in another group, or on a real member,
        # is not a collision.
        if GroupMember.objects.filter(
                group=self.context['group'],
                user__isnull=True, display_name=value).exists():
            raise serializers.ValidationError(
                "a ghost with this display name already exists in this group")
        return value

    def to_representation(self, instance):
        return GroupMemberSerializer(instance, context=self.context).data


class TransferSerializer(serializers.Serializer):
    """
    one suggested payment from who_owes_whom, for the ghost snapshot:
    from_member/to_member are member ids. Exists because Transfer is a
    namedtuple — default JSON rendering would flatten it to an array
    and lose the field names.
    """
    from_member = serializers.IntegerField()
    to_member = serializers.IntegerField()
    currency = serializers.CharField()
    amount = serializers.DecimalField(max_digits=14, decimal_places=2)


class CurrencyBalanceSerializer(serializers.Serializer):
    """one member's net in one currency: {"currency": "EUR", "amount":
    "-30.00"}; positive is owed to the member, negative is owed by them"""
    currency = serializers.CharField()
    amount = serializers.DecimalField(max_digits=14, decimal_places=2)


class MemberBalanceSerializer(serializers.Serializer):
    """one balances-endpoint row: member id, display name, and that
    member's per-currency nets from group_balances(), sorted by currency"""
    member = serializers.IntegerField()
    name = serializers.CharField()
    balances = CurrencyBalanceSerializer(many=True)


class GroupInviteSerializer(serializers.ModelSerializer):
    """
    create-input for a group invite: {"email": "mom@example.com"}.
    group, invited_by and the token fields are set by the view.
    Raises 400 when the email already belongs to an active
    member of the group.
    """

    class Meta:
        model = GroupInvite
        fields = ['email']

    def validate_email(self, value):
        # active only so a member who left can be re-invited (rejoin path)
        if GroupMember.objects.filter(
                group=self.context['group'], user__email__iexact=value,
                status=GroupMember.Status.ACTIVE).exists():
            raise serializers.ValidationError(
                "a member with this email is already in this group")
        return value