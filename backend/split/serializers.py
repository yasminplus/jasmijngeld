from rest_framework import serializers

from .models import ExpenseGroup, GroupMember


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
