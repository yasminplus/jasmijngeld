from decimal import Decimal

from rest_framework import serializers

from expenses.models import ExpenseCategory
from split.services import split_equal
from .models import ExpenseGroup, GroupExpense, GroupMember, Settlement


class GroupMemberSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    is_ghost = serializers.BooleanField(read_only=True)

    def get_name(self, obj):
        if obj.display_name:
            return obj.display_name
        return obj.user.full_name.strip() or obj.user.email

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


class SplitSerializer(serializers.Serializer):
    """
    the write-only split payload of a group expense:

        {"mode": "EQUAL", "participants": [7, 8, 9]}
        {"mode": "EXACT", "shares": [{"member": 7, "amount": "37.50"}, ...]}

    Contract:
    - mode is required whenever split is sent
    - equal requires participants and rejects shares; exact requires
      shares and rejects participants
    - no empty lists, no duplicate members (in either shape)
    - members are GroupMemberFields: active members of the group in the
      serializer context, which DRF passes down to nested serializers
    - the Σ == amount check lives in the parent serializer, as the amount field
      sits on the parent
    """
    mode = serializers.ChoiceField(choices=GroupExpense.SplitMode.choices)
    participants = GroupMemberField(many=True, allow_empty=False, required=False)
    shares = ExactShareSerializer(many=True, allow_empty=False, required=False)

    def validate(self, attrs):
        """mode/field pairing and duplicate checks, per the contract above"""
        if attrs['mode'] == GroupExpense.SplitMode.EQUAL:
            if 'shares' in attrs:
                raise serializers.ValidationError("equal mode rejects shares")
            if 'participants' not in attrs:
                raise serializers.ValidationError("equal mode requires participants")
            
            if len(attrs['participants']) != len(set(attrs['participants'])):
                raise serializers.ValidationError("duplicate members in participants")
            
        elif attrs['mode'] == GroupExpense.SplitMode.EXACT:
            if 'participants' in attrs:
                raise serializers.ValidationError("exact mode rejects participants")
            if 'shares' not in attrs:
                raise serializers.ValidationError("exact mode requires shares")

            if len(attrs['shares']) != len(set(s['member'] for s in attrs['shares'])):
                raise serializers.ValidationError("duplicate members in shares")
        
        return attrs


class GroupExpenseSerializer(serializers.ModelSerializer):
    payer = GroupMemberField()
    split = SplitSerializer(write_only=True, required=False)
    # by name, like ExpenseSerializer; ExpenseCategory.name isn't unique yet (planned for develop)
    category = serializers.SlugRelatedField(
        queryset=ExpenseCategory.objects.all(), slug_field='name',
        required=False, allow_null=True)

    class Meta:
        model = GroupExpense
        fields = ['id', 'group', 'amount', 'currency', 'date', 'description',
                  'category', 'payer', 'split_mode', 'split', 'logged_by',
                  'created_at', 'updated_at']
        # split_mode is read-only: the view writes it from split's mode,
        # it's never accepted as a bare field
        read_only_fields = ['group', 'split_mode', 'logged_by', 'created_at', 'updated_at']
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
        - a PATCH that changes amount without a split on an EXACT expense
          is a 400: the exact shares can't be trusted to still sum
        - last, normalize: attrs['split'] is replaced by
              {'mode': ..., 'pairs': [(member, amount), ...]}
          resolved so the view never branches on mode:
            equal -> members sorted by id, shares from split_equal
            exact -> the given shares, as-is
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
                and self.instance.split_mode == GroupExpense.SplitMode.EXACT:
            raise serializers.ValidationError(
                "amount can only change together with its split on an exact expense")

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

        return attrs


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
