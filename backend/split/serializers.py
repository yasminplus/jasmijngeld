from decimal import Decimal

from rest_framework import serializers

from expenses.models import ExpenseCategory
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


class GroupExpenseSerializer(serializers.ModelSerializer):
    payer = GroupMemberField()
    participants = GroupMemberField(many=True, allow_empty=False, write_only=True)
    # by name, like ExpenseSerializer; ExpenseCategory.name isn't unique yet (planned for develop)
    category = serializers.SlugRelatedField(
        queryset=ExpenseCategory.objects.all(), slug_field='name',
        required=False, allow_null=True)

    class Meta:
        model = GroupExpense
        fields = ['id', 'group', 'amount', 'currency', 'date', 'description', 'category', 'payer', 'participants', 'logged_by',  'created_at', 'updated_at']
        read_only_fields = ['group', 'logged_by', 'created_at', 'updated_at']
        extra_kwargs = {
            # optional: GroupExpense.save() falls back to the group's currency
            'currency': {'required': False},
            'amount': {'min_value': Decimal('0.01')},
        }

    def validate_participants(self, members):
        if len({m.id for m in members}) != len(members):
            raise serializers.ValidationError("Duplicate members.")
        return members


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
