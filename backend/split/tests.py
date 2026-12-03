from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from unittest.mock import MagicMock, patch
import base64
import json
import os
import shutil
import tempfile

import openai
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import APIException
from rest_framework.test import APIClient, APITestCase

from users.tests import ForceVerifyEmailAPIClient

from expenses.models import ExpenseCategory
from .models import (
    ExpenseGroup, GroupExpense, GroupExpenseItem, GroupExpenseShare,
    GroupInvite, GroupMember, Settlement)
from .services import Transfer, group_balances, itemized_shares, split_equal, split_weighted, who_owes_whom
from .tokens import generate_token, hash_token


def make_user(email, first_name="Test"):
    return get_user_model().objects.create_user(
        first_name=first_name, last_name="User", email=email, password="pw-12345-abc")


class GroupMemberConstraintTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com")
        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)

    def assert_integrity_error(self, **kwargs):
        with self.assertRaises(IntegrityError), transaction.atomic():
            GroupMember.objects.create(group=self.group, **kwargs)

    def test_same_user_twice_in_group_fails(self):
        GroupMember.objects.create(group=self.group, user=self.user)
        self.assert_integrity_error(user=self.user)

    def test_ghost_without_display_name_fails(self):
        self.assert_integrity_error(user=None, display_name="")

    def test_duplicate_ghost_name_in_group_fails(self):
        GroupMember.objects.create(group=self.group, display_name="Mom")
        self.assert_integrity_error(display_name="Mom")

    def test_same_ghost_name_in_other_group_ok(self):
        other = ExpenseGroup.objects.create(name="Flat", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=self.group, display_name="Mom")
        GroupMember.objects.create(group=other, display_name="Mom")

    def test_ghost_flag(self):
        ghost = GroupMember.objects.create(group=self.group, display_name="Mom")
        real = GroupMember.objects.create(group=self.group, user=self.user)
        self.assertTrue(ghost.is_ghost)
        self.assertFalse(real.is_ghost)


class GroupViewTest(APITestCase):
    client_class = ForceVerifyEmailAPIClient
    list_url = reverse('split:group-listcreate')

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        cls.other = make_user("putra@gmail.com", "Putra")

    def setUp(self):
        self.client.force_authenticate(user=self.user)

    def test_create_group_adds_creator_as_member(self):
        response = self.client.post(self.list_url, {"name": "Trip", "currency": "EUR"})
        self.assertEqual(response.status_code, 201)
        group = ExpenseGroup.objects.get()
        self.assertEqual(group.created_by, self.user)
        member = group.members.get()
        self.assertEqual(member.user, self.user)
        self.assertEqual(member.status, GroupMember.Status.ACTIVE)
        self.assertEqual(len(response.data['members']), 1)

    def test_create_group_invalid_currency_fails(self):
        response = self.client.post(self.list_url, {"name": "Trip", "currency": "XXX"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ExpenseGroup.objects.count(), 0)
        self.assertEqual(GroupMember.objects.count(), 0)

    def test_create_ignores_created_by_and_archived_at(self):
        self.client.post(self.list_url, {
            "name": "Trip", "currency": "EUR",
            "created_by": self.other.id, "archived_at": "2026-01-01T00:00:00Z"})
        group = ExpenseGroup.objects.get()
        self.assertEqual(group.created_by, self.user)
        self.assertIsNone(group.archived_at)

    def test_list_only_shows_own_groups(self):
        mine = ExpenseGroup.objects.create(name="Mine", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=mine, user=self.user)
        theirs = ExpenseGroup.objects.create(name="Theirs", currency="EUR", created_by=self.other)
        GroupMember.objects.create(group=theirs, user=self.other)

        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([g['name'] for g in response.data['results']], ["Mine"])

    def test_list_excludes_group_after_leaving(self):
        group = ExpenseGroup.objects.create(name="Old", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user, status=GroupMember.Status.LEFT)
        response = self.client.get(self.list_url)
        self.assertEqual(response.data['results'], [])

    def test_list_has_no_duplicates_with_multiple_members(self):
        group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user)
        GroupMember.objects.create(group=group, user=self.other)
        response = self.client.get(self.list_url)
        self.assertEqual(len(response.data['results']), 1)

    def test_retrieve_shows_members(self):
        group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user)
        GroupMember.objects.create(group=group, user=self.other)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual({m['name'] for m in response.data['members']}, {"Dewi User", "Putra User"})
        self.assertNotIn('view_token_hash', response.data['members'][0])

    def test_retrieve_non_member_gets_404(self):
        group = ExpenseGroup.objects.create(name="Theirs", currency="EUR", created_by=self.other)
        GroupMember.objects.create(group=group, user=self.other)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 404)

    def test_unauthenticated_rejected(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.list_url).status_code, 401)
        self.assertEqual(self.client.post(self.list_url, {"name": "x", "currency": "EUR"}).status_code, 401)

    def test_retrieve_unauthenticated_rejected(self):
        group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user)
        self.client.force_authenticate(user=None)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 401)

    def test_retrieve_group_after_leaving_gets_404(self):
        group = ExpenseGroup.objects.create(name="Old", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user, status=GroupMember.Status.LEFT)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 404)

    def test_create_rolls_back_group_when_member_creation_fails(self):
        # assertLogs replaces django.request's AdminEmailHandler, whose traceback rendering
        # crashes on this Django/Python combo for any 5xx response
        with patch('split.views.GroupMember.objects.create', side_effect=APIException("boom")), \
                self.assertLogs('django.request', level='ERROR'):
            response = self.client.post(self.list_url, {"name": "Trip", "currency": "EUR"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(ExpenseGroup.objects.count(), 0)
        self.assertEqual(GroupMember.objects.count(), 0)


class GroupUnverifiedEmailTest(APITestCase):
    # plain APIClient on purpose: ForceVerifyEmailAPIClient would mark the user as verified
    list_url = reverse('split:group-listcreate')

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)
        GroupMember.objects.create(group=cls.group, user=cls.user)

    def setUp(self):
        self.assertFalse(self.user.is_verified)
        self.client.force_authenticate(user=self.user)

    def test_list_rejected(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 403)

    def test_create_rejected(self):
        response = self.client.post(self.list_url, {"name": "New", "currency": "EUR"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(ExpenseGroup.objects.count(), 1)

    def test_retrieve_rejected(self):
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': self.group.id}))
        self.assertEqual(response.status_code, 403)


class SplitEqualTest(SimpleTestCase):
    def test_even_split(self):
        self.assertEqual(split_equal(Decimal('100.00'), 4), [Decimal('25.00')] * 4)

    def test_single_person_gets_everything(self):
        self.assertEqual(split_equal(Decimal('3.00'), 1), [Decimal('3.00')])

    def test_remainder_of_one_cent_goes_to_first_person(self):
        self.assertEqual(
            split_equal(Decimal('100.00'), 3),
            [Decimal('33.34'), Decimal('33.33'), Decimal('33.33')])

    def test_remainder_of_two_cents_goes_to_first_two_people(self):
        self.assertEqual(
            split_equal(Decimal('10.01'), 3),
            [Decimal('3.34'), Decimal('3.34'), Decimal('3.33')])

    def test_amount_smaller_than_one_cent_per_person_gives_zero_shares(self):
        self.assertEqual(split_equal(Decimal('0.01'), 2), [Decimal('0.01'), Decimal('0')])

    def test_integer_amount_without_decimals(self):
        self.assertEqual(sum(split_equal(Decimal('10'), 3)), Decimal('10'))

    def test_trailing_zeros_beyond_two_places_accepted(self):
        self.assertEqual(
            split_equal(Decimal('10.000'), 3),
            [Decimal('3.34'), Decimal('3.33'), Decimal('3.33')])

    def test_large_idr_amount(self):
        shares = split_equal(Decimal('1000000000000.00'), 7)
        self.assertEqual(sum(shares), Decimal('1000000000000.00'))

    def test_shares_always_sum_to_amount(self):
        amounts = ['0.01', '0.02', '0.99', '1.00', '9.99', '10.01', '100.00', '123456.78']
        for amount in amounts:
            for n in range(1, 13):
                with self.subTest(amount=amount, n=n):
                    shares = split_equal(Decimal(amount), n)
                    self.assertEqual(len(shares), n)
                    self.assertEqual(sum(shares), Decimal(amount))
                    self.assertGreaterEqual(min(shares), 0)
                    # nobody pays more than one cent above anybody else
                    self.assertLessEqual(max(shares) - min(shares), Decimal('0.01'))

    def test_more_than_two_decimal_places_rejected(self):
        with self.assertRaisesMessage(ValueError, "two decimal places"):
            split_equal(Decimal('10.005'), 3)

    def test_zero_and_negative_amount_rejected(self):
        for amount in ['0', '-10.00']:
            with self.subTest(amount=amount), self.assertRaisesMessage(ValueError, "positive"):
                split_equal(Decimal(amount), 3)

    def test_nan_and_infinity_rejected(self):
        for amount in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(amount=amount), self.assertRaisesMessage(ValueError, "positive"):
                split_equal(Decimal(amount), 3)

    def test_fewer_than_one_person_rejected(self):
        for n in [0, -1]:
            with self.subTest(n=n), self.assertRaisesMessage(ValueError, "at least 1"):
                split_equal(Decimal('10.00'), n)


class SplitWeightedTest(SimpleTestCase):
    """proportional split for tax/service distribution"""

    def test_proportional_split(self):
        """90 across weights 20/25/45 (which sum to 90): shares are the weights themselves"""
        weights = [Decimal('20'), Decimal('25'), Decimal('45')]
        self.assertEqual(split_weighted(Decimal('90'), weights), weights)

    def test_fractional_weights(self):
        """weights aren't money: subtotals, halves and 4dp magnitudes all work"""
        # monetary subtotals that already sum to the amount: shares are the weights
        weights = [Decimal('12.34'), Decimal('56.78'), Decimal('30.88')]
        self.assertEqual(split_weighted(Decimal('100.00'), weights), weights)
        # true fractions: 10.00 in a 1:3 ratio
        self.assertEqual(
            split_weighted(Decimal('10.00'), [Decimal('0.5'), Decimal('1.5')]),
            [Decimal('2.50'), Decimal('7.50')])
        # high-precision weights: exact only because the math runs in Fraction,
        # not Decimal division with its 28-digit context rounding
        self.assertEqual(
            split_weighted(Decimal('3.00'),
                           [Decimal('0.0001'), Decimal('0.0002'), Decimal('0.0003')]),
            [Decimal('0.50'), Decimal('1'), Decimal('1.50')])

    def test_leftover_cent_goes_to_largest_remainder(self):
        """1.00 across weights 1/2: floors give 0.33/0.66, the cent goes to the bigger remainder"""
        self.assertEqual(
            split_weighted(Decimal('1.00'), [Decimal('1'), Decimal('2')]),
            [Decimal('0.33'), Decimal('0.67')])

    def test_remainder_tie_broken_by_position(self):
        """0.01 across equal weights 1/1: equal remainders, the earlier position gets the cent"""
        self.assertEqual(
            split_weighted(Decimal('0.01'), [Decimal('1'), Decimal('1')]),
            [Decimal('0.01'), Decimal('0')])

    def test_multi_cent_leftover_with_tie(self):
        """0.13 over [1,1,3]: two cents to two different members; positions 0/1 tie, only 0 gets one"""
        self.assertEqual(
            split_weighted(Decimal('0.13'), [Decimal('1'), Decimal('1'), Decimal('3')]),
            [Decimal('0.03'), Decimal('0.02'), Decimal('0.08')])

    def test_identity_with_split_equal(self):
        """uniform weights are equal split: split_weighted(a, [1]*n) == split_equal(a, n)"""
        amounts = ['0.01', '1.00', '10.01', '100.00', '999999999999.99']
        for amount in amounts:
            for n in range(1, 10):
                with self.subTest(amount=amount, n=n):
                    self.assertEqual(
                        split_weighted(Decimal(amount), [Decimal(1)] * n),
                        split_equal(Decimal(amount), n))

    def test_zero_weight_member_gets_zero(self):
        """100 across weights 1/0/3: the middle member gets exactly 0, the others 25 and 75"""
        self.assertEqual(
            split_weighted(Decimal('100.00'), [Decimal('1'), Decimal('0'), Decimal('3')]),
            [Decimal('25'), Decimal('0'), Decimal('75')])
        # a zero-weight member can never absorb a leftover cent: its remainder is exactly 0
        self.assertEqual(
            split_weighted(Decimal('1.00'), [Decimal('0'), Decimal('1'), Decimal('2')]),
            [Decimal('0'), Decimal('0.33'), Decimal('0.67')])

    def test_max_amount_with_uneven_weights(self):
        """the max_digits=14 boundary amount with a 2:3 split still sums exactly"""
        self.assertEqual(
            split_weighted(Decimal('999999999999.99'), [Decimal('2'), Decimal('3')]),
            [Decimal('400000000000'), Decimal('599999999999.99')])

    def test_shares_always_sum_to_amount(self):
        """property test: over amounts and weight sets, len matches, the sum is exact,
        and every share is within one cent of its perfect proportion"""
        cases = [
            ('100.00', [1, 2, 3]),
            ('0.03', [7, 3]),
            ('10.05', [5, 5, 5, 5]),
            ('123.45', [999, 1]),
            ('1.00', [1, 1, 1]),
            ('999.99', [2, 3, 5, 7, 11]),
            ('100.00', [0, 1, 3]),        # a zero-weight member under the invariant net
            ('100.00', ['0.5', '1.5']),   # fractional weights, str so Decimal() parses them
        ]
        for amount_str, raw_weights in cases:
            with self.subTest(amount=amount_str, weights=raw_weights):
                amount = Decimal(amount_str)
                weights = [Decimal(w) for w in raw_weights]
                shares = split_weighted(amount, weights)
                self.assertEqual(len(shares), len(weights))
                self.assertEqual(sum(shares), amount)
                # every share within one cent of its exact slice
                total = sum(weights)
                for share, weight in zip(shares, weights):
                    perfect = Fraction(amount) * Fraction(weight) / Fraction(total)
                    self.assertLessEqual(abs(Fraction(share) - perfect), Fraction(1, 100))

    def test_amount_and_weight_validation(self):
        """non-positive or 3dp amounts, negative/empty/all-zero/NaN/Inf weights: ValueError each"""
        for amount, message in [('0', 'positive'), ('-10.00', 'positive'), ('NaN', 'positive'),
                                ('Infinity', 'positive'), ('10.005', 'two decimal places')]:
            with self.subTest(amount=amount), self.assertRaisesMessage(ValueError, message):
                split_weighted(Decimal(amount), [Decimal(1)])
        for weights, message in [([], 'At least one weight'),
                                 ([Decimal(-1)], 'finite and non-negative'),
                                 ([Decimal(1), Decimal('NaN')], 'finite and non-negative'),
                                 ([Decimal('Infinity'), Decimal(2)], 'finite and non-negative'),
                                 ([Decimal(0), Decimal(0)], 'positive number')]:
            with self.subTest(weights=weights), self.assertRaisesMessage(ValueError, message):
                split_weighted(Decimal('10.00'), weights)

    def test_weights_with_trailing_zeros(self):
        """Decimal('20.000') as a weight is fine: weights aren't money, no 2dp rule"""
        self.assertEqual(
            split_weighted(Decimal('90'), [Decimal('20.000'), Decimal('25'), Decimal('45.00')]),
            [Decimal('20'), Decimal('25'), Decimal('45')])


class SplitItemizedTest(SimpleTestCase):
    """the itemized pipeline: per-item weighted splits + proportional tax/service"""

    def test_shared_items_with_tax(self):
        """uniform weights: 30.00 by three and 10.02 by two, unsorted payload;
        subtotals 15.01/15.01/10.00, tax 2.01 with the leftover cent going to
        the first of the two tied members"""
        items = [
            (Decimal('30.00'), [(3, 1), (1, 1), (2, 1)]),
            (Decimal('10.02'), [(1, 1), (2, 1)]),
        ]
        self.assertEqual(
            itemized_shares(items, Decimal('2.01'), Decimal('0')),
            {1: Decimal('15.77'), 2: Decimal('15.76'), 3: Decimal('10.50')})

    def test_ratio_item(self):
        """2:1 weights on 10.01, payload unsorted: the 2-weight member pays 6.67,
        the leftover cent goes to the larger remainder (the 1-weight member)"""
        items = [(Decimal('10.01'), [(2, 1), (1, 2)])]
        self.assertEqual(
            itemized_shares(items, Decimal('0'), Decimal('0')),
            {1: Decimal('6.67'), 2: Decimal('3.34')})

    def test_weights_as_exact_amounts(self):
        """weights that sum to the item amount come back verbatim: eating 12.50
        and 8.00 of a 20.50 dish, payload unsorted"""
        items = [(Decimal('20.50'), [(2, Decimal('8.00')), (1, Decimal('12.50'))])]
        self.assertEqual(
            itemized_shares(items, Decimal('0'), Decimal('0')),
            {1: Decimal('12.50'), 2: Decimal('8.00')})

    def test_omitted_weight_is_one(self):
        """a bare (member,) pair behaves like weight 1"""
        items = [(Decimal('9.99'), [(1,), (2,)])]
        self.assertEqual(
            itemized_shares(items, Decimal('0'), Decimal('0')),
            {1: Decimal('5.00'), 2: Decimal('4.99')})

    def test_individual_items(self):
        """one member eats alone, two share another: equal subtotals split tax evenly"""
        items = [(Decimal('10.00'), [(1,)]), (Decimal('20.00'), [(2,), (3,)])]
        self.assertEqual(
            itemized_shares(items, Decimal('3.00'), Decimal('0')),
            {1: Decimal('11.00'), 2: Decimal('11.00'), 3: Decimal('11.00')})

    def test_item_leftover_cents_by_id(self):
        """each item splits independently: 0.02 by three gives the two cents
        to the lowest ids, the third member holds 0.00"""
        items = [(Decimal('0.02'), [(2,), (3,), (1,)])]
        self.assertEqual(
            itemized_shares(items, Decimal('0'), Decimal('0')),
            {1: Decimal('0.01'), 2: Decimal('0.01'), 3: Decimal('0')})

    def test_weight_sort_regression(self):
        """regression: weights must travel with their ids through the sort --
        payload (2, 5), (1, 1) must charge member 2 the 5/6 share, not member 1"""
        items = [(Decimal('10.00'), [(2, 5), (1, 1)])]
        self.assertEqual(
            itemized_shares(items, Decimal('0'), Decimal('0')),
            {1: Decimal('1.67'), 2: Decimal('8.33')})

    def test_zero_weight_item_participant(self):
        """weight 0 on one item: pays nothing for it, keeps the share of the
        other item, and tax follows the resulting subtotals"""
        items = [(Decimal('10.00'), [(1, 0), (2, 1)]),
                 (Decimal('10.00'), [(1,), (2,)])]
        self.assertEqual(
            itemized_shares(items, Decimal('3.00'), Decimal('0')),
            {1: Decimal('5.75'), 2: Decimal('17.25')})

    def test_zero_subtotal_member_pays_no_tax(self):
        """0.01 by three leaves two members at 0.00: as zero weights they
        get no share of the tax either"""
        items = [(Decimal('0.01'), [(1,), (2,), (3,)])]
        self.assertEqual(
            itemized_shares(items, Decimal('1.00'), Decimal('0')),
            {1: Decimal('1.01'), 2: Decimal('0'), 3: Decimal('0')})

    def test_tax_and_service_dont_compound(self):
        """service weights are the subtotals, not the tax-adjusted totals:
        30/10 subtotals get tax 3.00 -> 2.25/0.75, then service 4.00 still
        splits 3.00/1.00 (compounded it would be 2.98/1.02)"""
        items = [(Decimal('30.00'), [(1,)]), (Decimal('10.00'), [(2,)])]
        self.assertEqual(
            itemized_shares(items, Decimal('3.00'), Decimal('4.00')),
            {1: Decimal('35.25'), 2: Decimal('11.75')})

    def test_weights_arent_money(self):
        """weights have no two-decimal rule: 1.00 over 0.0001:0.0003 splits 25/75"""
        items = [(Decimal('1.00'), [(1, Decimal('0.0001')), (2, Decimal('0.0003'))])]
        self.assertEqual(
            itemized_shares(items, Decimal('0'), Decimal('0')),
            {1: Decimal('0.25'), 2: Decimal('0.75')})

    def test_shares_always_sum_to_receipt_total(self):
        """property: Σ values == Σ items + tax + service, exactly, and only
        item participants get keys"""
        cases = [
            ([(10.00, [(1, 1), (2, 1)])], '0.00', '0.00'),
            ([(10.00, [(1, 2), (2, 1)]), (5.55, [(2,), (3, 3)])], '1.23', '0.45'),
            ([(0.01, [(1,), (2,), (3,)])], '7.77', '7.77'),
            ([(33.33, [(1, 3)]), (33.33, [(2,)]), (33.34, [(3,), (4,)])], '99.99', '0.01'),
            ([(999999999999.99, [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)])], '0.01', '0.00'),
        ]
        for raw_items, tax, service in cases:
            with self.subTest(items=raw_items, tax=tax, service=service):
                items = [(Decimal(str(amount)), participants)
                         for amount, participants in raw_items]
                shares = itemized_shares(items, Decimal(tax), Decimal(service))
                expected = (sum(Decimal(str(a)) for a, _ in raw_items)
                            + Decimal(tax) + Decimal(service))
                self.assertEqual(sum(shares.values()), expected)
                participants = {pair[0] for _, ps in raw_items for pair in ps}
                self.assertEqual(set(shares), participants)

    def test_validation(self):
        """no items, an item without/duplicate participants, bad item amounts,
        tax, service or weights: ValueError each"""
        with self.assertRaisesMessage(ValueError, "At least one item"):
            itemized_shares([], Decimal('0'), Decimal('0'))
        for items, message in [
                ([(Decimal('10.00'), [])], "at least one participant"),
                ([(Decimal('10.00'), [(1,), (1, 2)])], "Duplicate participants")]:
            with self.subTest(items=items), self.assertRaisesMessage(ValueError, message):
                itemized_shares(items, Decimal('0'), Decimal('0'))
        for amount in ['0', '-1.00', 'NaN', 'Infinity', '1.005']:
            with self.subTest(amount=amount), self.assertRaisesMessage(ValueError, "Item amounts"):
                itemized_shares([(Decimal(amount), [(1,)])], Decimal('0'), Decimal('0'))
        for tax in ['-1.00', 'NaN', 'Infinity', '1.005']:
            with self.subTest(tax=tax), self.assertRaisesMessage(ValueError, "Tax"):
                itemized_shares([(Decimal('1.00'), [(1,)])], Decimal(tax), Decimal('0'))
        for service in ['-1.00', 'NaN', '1.005']:
            with self.subTest(service=service), self.assertRaisesMessage(ValueError, "Service"):
                itemized_shares([(Decimal('1.00'), [(1,)])], Decimal('0'), Decimal(service))
        # weight rules, enforced inside split_weighted
        for items, message in [
                ([(Decimal('10.00'), [(1, -1), (2,)])], "finite and non-negative"),
                ([(Decimal('10.00'), [(1, 0), (2, 0)])], "sum to a positive number")]:
            with self.subTest(items=items), self.assertRaisesMessage(ValueError, message):
                itemized_shares(items, Decimal('0'), Decimal('0'))


class GroupExpenseViewTestBase(APITestCase):
    client_class = ForceVerifyEmailAPIClient

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        cls.friend = make_user("putra@gmail.com", "Putra")
        cls.outsider = make_user("sari@gmail.com", "Sari")

        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)
        cls.m_user = GroupMember.objects.create(group=cls.group, user=cls.user)
        cls.m_friend = GroupMember.objects.create(group=cls.group, user=cls.friend)
        cls.m_ghost = GroupMember.objects.create(group=cls.group, display_name="Mom")

        cls.other_group = ExpenseGroup.objects.create(name="Flat", currency="IDR", created_by=cls.outsider)
        cls.m_other = GroupMember.objects.create(group=cls.other_group, user=cls.outsider)

        cls.url = reverse('split:expense-listcreate', kwargs={'group_id': cls.group.id})

    def setUp(self):
        self.client.force_authenticate(user=self.user)

    def payload(self, **overrides):
        data = {
            "amount": "90.00",
            "date": "2026-10-20",
            "description": "Dinner",
            "payer": self.m_user.id,
            "split": {"mode": "EQUAL",
                      "participants": [self.m_user.id, self.m_friend.id, self.m_ghost.id]},
        }
        data.update(overrides)
        return data

    def post(self, url=None, **overrides):
        return self.client.post(url or self.url, self.payload(**overrides), format='json')

    def assert_nothing_created(self):
        self.assertEqual(GroupExpense.objects.count(), 0)
        self.assertEqual(GroupExpenseShare.objects.count(), 0)

    def add_expense(self, payer, participants, amount, currency=None):
        """expense with equal shares, the same way the create view does"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=payer, logged_by=self.user,
            amount=Decimal(amount), currency=currency or self.group.currency,
            date=date(2026, 10, 20), description="Test expense")
        members = sorted(participants, key=lambda m: m.id)
        shares = split_equal(expense.amount, len(members))
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=share)
            for member, share in zip(members, shares))
        return expense


class GroupExpenseCreateTest(GroupExpenseViewTestBase):
    def test_create_expense_with_equal_shares(self):
        response = self.post()
        self.assertEqual(response.status_code, 201)
        expense = GroupExpense.objects.get()
        self.assertEqual(expense.group, self.group)
        self.assertEqual(expense.payer, self.m_user)
        self.assertEqual(expense.logged_by, self.user)
        self.assertEqual(expense.amount, Decimal('90.00'))
        shares = {s.member_id: s.share for s in expense.shares.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('30.00'),
            self.m_friend.id: Decimal('30.00'),
            self.m_ghost.id: Decimal('30.00')})

    def test_uneven_split_shares_sum_to_amount(self):
        self.post(amount="100.00")
        shares = GroupExpenseShare.objects.all()
        self.assertEqual(sum(s.share for s in shares), Decimal('100.00'))
        self.assertEqual(sorted(s.share for s in shares), [Decimal('33.33'), Decimal('33.33'), Decimal('33.34')])

    def test_extra_cent_goes_to_lowest_member_id_regardless_of_request_order(self):
        ids = [self.m_ghost.id, self.m_friend.id, self.m_user.id]
        self.post(amount="100.00", split={"mode": "EQUAL", "participants": ids})
        lowest = min(ids)
        self.assertEqual(GroupExpenseShare.objects.get(member_id=lowest).share, Decimal('33.34'))

    def test_only_selected_participants_get_shares(self):
        self.post(amount="50.00",
                  split={"mode": "EQUAL", "participants": [self.m_user.id, self.m_friend.id]})
        self.assertEqual(GroupExpenseShare.objects.count(), 2)
        self.assertFalse(GroupExpenseShare.objects.filter(member=self.m_ghost).exists())

    def test_payer_does_not_have_to_be_a_participant(self):
        response = self.post(payer=self.m_user.id,
                             split={"mode": "EQUAL", "participants": [self.m_friend.id]})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(GroupExpenseShare.objects.get().member, self.m_friend)

    def test_ghost_can_be_payer(self):
        response = self.post(payer=self.m_ghost.id)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(GroupExpense.objects.get().payer, self.m_ghost)

    def test_response_hides_split_and_group_in_body_is_ignored(self):
        response = self.post(group=self.other_group.id)
        self.assertEqual(response.status_code, 201)
        self.assertNotIn('split', response.data)
        self.assertEqual(response.data['split_mode'], "EQUAL")
        self.assertEqual(GroupExpense.objects.get().group, self.group)

    def test_logged_by_in_body_is_ignored(self):
        self.post(logged_by=self.friend.id)
        self.assertEqual(GroupExpense.objects.get().logged_by, self.user)

    def test_currency_defaults_to_group_currency(self):
        response = self.post()
        self.assertEqual(response.data['currency'], "EUR")
        self.assertEqual(GroupExpense.objects.get().currency, "EUR")

    def test_currency_can_override_group_currency(self):
        self.post(currency="USD")
        self.assertEqual(GroupExpense.objects.get().currency, "USD")

    def test_invalid_currency_rejected(self):
        self.assertEqual(self.post(currency="XXX").status_code, 400)
        self.assert_nothing_created()

    def test_category_by_name(self):
        ExpenseCategory.objects.create(name="Food")
        response = self.post(category="Food")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['category'], "Food")
        self.assertEqual(GroupExpense.objects.get().category.name, "Food")

    def test_category_is_optional(self):
        self.assertEqual(self.post().status_code, 201)
        self.assertIsNone(GroupExpense.objects.get().category)
        self.assertEqual(self.post(category=None).status_code, 201)

    def test_unknown_category_rejected(self):
        self.assertEqual(self.post(category="Nope").status_code, 400)
        self.assert_nothing_created()

    def test_description_is_required(self):
        data = self.payload()
        del data['description']
        response = self.client.post(self.url, data, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('description', response.data)

    def test_create_response_shape(self):
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(set(response.data.keys()), {
            'id', 'group', 'amount', 'currency', 'date', 'description',
            'category', 'payer', 'split_mode', 'items', 'shares',
            'tax', 'service',
            'logged_by', 'created_at', 'updated_at'})
        self.assertEqual(response.data['group'], self.group.id)
        self.assertEqual(response.data['split_mode'], "EQUAL")
        self.assertEqual(response.data['amount'], '90.00')
        self.assertEqual(response.data['currency'], 'EUR')
        self.assertEqual(response.data['date'], '2026-10-20')
        self.assertEqual(response.data['description'], 'Dinner')
        self.assertIsNone(response.data['category'])
        self.assertEqual(response.data['payer'], self.m_user.id)
        self.assertEqual(response.data['logged_by'], self.user.id)

    def test_amount_at_max_digits_accepted(self):
        response = self.post(amount="999999999999.99")
        self.assertEqual(response.status_code, 201)
        expense = GroupExpense.objects.get()
        self.assertEqual(expense.amount, Decimal('999999999999.99'))
        self.assertEqual(sum(s.share for s in expense.shares.all()), Decimal('999999999999.99'))


class GroupExpenseValidationTest(GroupExpenseViewTestBase):
    def assert_rejected(self, field, **overrides):
        response = self.post(**overrides)
        self.assertEqual(response.status_code, 400)
        self.assertIn(field, response.data)
        self.assert_nothing_created()

    def test_zero_amount_rejected(self):
        self.assert_rejected('amount', amount="0")

    def test_negative_amount_rejected(self):
        self.assert_rejected('amount', amount="-10.00")

    def test_amount_below_one_cent_rejected(self):
        self.assert_rejected('amount', amount="0.001")

    def test_missing_amount_rejected(self):
        data = self.payload()
        del data['amount']
        self.assertEqual(self.client.post(self.url, data, format='json').status_code, 400)

    def test_payer_from_another_group_rejected(self):
        self.assert_rejected('payer', payer=self.m_other.id)

    def test_payer_who_left_rejected(self):
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        self.assert_rejected('payer', payer=self.m_friend.id)

    def test_nonexistent_payer_rejected(self):
        self.assert_rejected('payer', payer=999999)

    def test_participant_from_another_group_rejected(self):
        self.assert_rejected('split', split={"mode": "EQUAL",
                                             "participants": [self.m_user.id, self.m_other.id]})

    def test_participant_who_left_rejected(self):
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        self.assert_rejected('split', split={"mode": "EQUAL",
                                             "participants": [self.m_user.id, self.m_friend.id]})

    def test_duplicate_participants_rejected(self):
        self.assert_rejected('split', split={"mode": "EQUAL",
                                             "participants": [self.m_user.id, self.m_user.id]})

    def test_empty_participants_rejected(self):
        self.assert_rejected('split', split={"mode": "EQUAL", "participants": []})

    def test_missing_participants_rejected(self):
        # equal mode without a participants key at all
        self.assert_rejected('split', split={"mode": "EQUAL"})

    def test_amount_with_three_decimals_rejected(self):
        # split_equal would raise ValueError; the serializer should reject it first with a 400
        self.assert_rejected('amount', amount="10.005")

    def test_amount_over_max_digits_rejected(self):
        # max_digits=14, decimal_places=2, so at most 12 integer digits
        self.assert_rejected('amount', amount="1000000000000.00")

    def test_description_over_100_chars_rejected(self):
        # TextField max_length is only enforced by the serializer, not the database
        self.assert_rejected('description', description="x" * 101)

    def test_blank_description_rejected(self):
        # blank string is a different path from the missing key tested above
        self.assert_rejected('description', description="")


class GroupExpenseAccessTest(GroupExpenseViewTestBase):
    def test_non_member_gets_404_on_create_and_list(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.post().status_code, 404)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assert_nothing_created()

    def test_member_who_left_gets_404(self):
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.post().status_code, 404)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_nonexistent_group_gets_404(self):
        url = reverse('split:expense-listcreate', kwargs={'group_id': 999999})
        self.assertEqual(self.post(url=url).status_code, 404)

    def test_unauthenticated_rejected(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.post().status_code, 401)
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_unverified_email_rejected(self):
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        self.friend.is_verified = False
        self.friend.save()
        client.force_authenticate(user=self.friend)
        self.assertEqual(client.get(self.url).status_code, 403)
        self.assertEqual(client.post(self.url, self.payload(), format='json').status_code, 403)
        self.assert_nothing_created()

    def test_member_of_both_groups_only_sees_this_groups_expenses(self):
        both = make_user("rika@gmail.com", "Rika")
        GroupMember.objects.create(group=self.group, user=both)
        GroupMember.objects.create(group=self.other_group, user=both)
        GroupExpense.objects.create(
            group=self.group, payer=self.m_user, logged_by=self.user,
            amount=Decimal('10.00'), date=date(2026, 10, 20), description="Trip")
        GroupExpense.objects.create(
            group=self.other_group, payer=self.m_other, logged_by=self.outsider,
            amount=Decimal('10.00'), date=date(2026, 10, 20), description="Flat")
        self.client.force_authenticate(user=both)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([e['description'] for e in response.data['results']], ["Trip"])

    def test_member_of_both_groups_cannot_use_other_group_payer(self):
        # the payer is a valid member of the user's other group, but not of this group
        both = make_user("rika@gmail.com", "Rika")
        GroupMember.objects.create(group=self.group, user=both)
        GroupMember.objects.create(group=self.other_group, user=both)
        self.client.force_authenticate(user=both)
        response = self.post(payer=self.m_other.id)
        self.assertEqual(response.status_code, 400)
        self.assertIn('payer', response.data)
        self.assert_nothing_created()


class GroupExpenseTransactionTest(GroupExpenseViewTestBase):
    def test_expense_rolled_back_when_share_creation_fails(self):
        # assertLogs replaces django.request's AdminEmailHandler, whose traceback rendering
        # crashes on this Django/Python combo for any 5xx response
        with patch('split.views.GroupExpenseShare.objects.bulk_create', side_effect=APIException("boom")), \
                self.assertLogs('django.request', level='ERROR'):
            response = self.post()
        self.assertEqual(response.status_code, 500)
        self.assert_nothing_created()


class GroupExpenseListTest(GroupExpenseViewTestBase):
    def make_expense(self, group, payer, description, **kwargs):
        return GroupExpense.objects.create(
            group=group, payer=payer, logged_by=self.user, amount=Decimal('10.00'),
            date=date(2026, 10, 20), description=description, **kwargs)

    def test_lists_only_this_groups_expenses(self):
        self.make_expense(self.group, self.m_user, "Mine")
        self.make_expense(self.other_group, self.m_other, "Theirs")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([e['description'] for e in response.data['results']], ["Mine"])

    def test_excludes_soft_deleted_expenses(self):
        self.make_expense(self.group, self.m_user, "Kept")
        self.make_expense(self.group, self.m_user, "Gone", deleted_at=timezone.now())
        response = self.client.get(self.url)
        self.assertEqual([e['description'] for e in response.data['results']], ["Kept"])

    def test_newest_date_first(self):
        old = self.make_expense(self.group, self.m_user, "Old")
        old.date = date(2026, 1, 1)
        old.save()
        self.make_expense(self.group, self.m_user, "New")
        response = self.client.get(self.url)
        self.assertEqual([e['description'] for e in response.data['results']], ["New", "Old"])

    def test_every_member_sees_the_expense(self):
        self.make_expense(self.group, self.m_user, "Shared")
        self.client.force_authenticate(user=self.friend)
        response = self.client.get(self.url)
        self.assertEqual(len(response.data['results']), 1)

    def test_list_item_shape(self):
        self.make_expense(self.group, self.m_user, "Dinner")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        item = response.data['results'][0]
        self.assertEqual(set(item.keys()), {
            'id', 'group', 'amount', 'currency', 'date', 'description',
            'category', 'payer', 'split_mode', 'items', 'shares',
            'tax', 'service',
            'logged_by', 'created_at', 'updated_at'})

    def test_pagination_second_page(self):
        for i in range(51):
            self.make_expense(self.group, self.m_user, f"E{i}")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 51)
        self.assertEqual(len(response.data['results']), 50)
        self.assertIsNotNone(response.data['next'])
        page2 = self.client.get(response.data['next'])
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.data['results']), 1)


class GroupExpenseSharesReadTest(GroupExpenseViewTestBase):
    """the read response carries the share rows (member + share), so the
    frontend can show each member's part for every split mode"""

    def detail_url(self, expense):
        return reverse('split:expense-retrieveupdatedelete',
                       kwargs={'group_id': self.group.id, 'id': expense.id})

    def test_equal_shares_on_read(self):
        self.post()  # 90.00 split among the three base members
        response = self.client.get(self.url)
        shares = response.data['results'][0]['shares']
        self.assertEqual(shares, [
            {'member': self.m_user.id, 'share': '30.00'},
            {'member': self.m_friend.id, 'share': '30.00'},
            {'member': self.m_ghost.id, 'share': '30.00'}])

    def test_uneven_equal_shares_on_read(self):
        """100.00 over three people: the leftover cent goes to the
        lowest member id and every value is read back as stored"""
        self.post(amount="100.00")
        response = self.client.get(self.url)
        self.assertEqual(response.data['results'][0]['shares'], [
            {'member': self.m_user.id, 'share': '33.34'},
            {'member': self.m_friend.id, 'share': '33.33'},
            {'member': self.m_ghost.id, 'share': '33.33'}])

    def test_exact_shares_read_in_member_id_order(self):
        self.post(amount="50.00", split={"mode": "EXACT", "shares": [
            {"member": self.m_ghost.id, "amount": "10.00"},
            {"member": self.m_user.id, "amount": "25.00"},
            {"member": self.m_friend.id, "amount": "15.00"}]})
        response = self.client.get(self.url)
        # ghost listed first in the request; rows come back by member id
        self.assertEqual(response.data['results'][0]['shares'], [
            {'member': self.m_user.id, 'share': '25.00'},
            {'member': self.m_friend.id, 'share': '15.00'},
            {'member': self.m_ghost.id, 'share': '10.00'}])

    def test_itemized_shares_sum_to_amount(self):
        self.post(amount="12.00", split={"mode": "ITEMIZED", "items": [
            {"name": "Main", "amount": "9.00",
             "participants": [{"member": self.m_user.id}, {"member": self.m_friend.id}]},
            {"name": "Drinks", "amount": "3.00",
             "participants": [{"member": self.m_user.id}]}],
            "tax": "0.00", "service": "0.00"})
        response = self.client.get(self.url)
        # ghost is in no item, so ghost gets no share row
        self.assertEqual(response.data['results'][0]['shares'], [
            {'member': self.m_user.id, 'share': '7.50'},
            {'member': self.m_friend.id, 'share': '4.50'}])

    def test_detail_carries_shares(self):
        self.post()
        expense = GroupExpense.objects.get()
        response = self.client.get(self.detail_url(expense))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['shares'], [
            {'member': self.m_user.id, 'share': '30.00'},
            {'member': self.m_friend.id, 'share': '30.00'},
            {'member': self.m_ghost.id, 'share': '30.00'}])


class GroupBalancesTest(TestCase):
    """group_balances() per member, per currency"""

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)
        cls.m_user = GroupMember.objects.create(group=cls.group, user=cls.user)
        cls.m_friend = GroupMember.objects.create(
            group=cls.group, user=make_user("putra@gmail.com", "Putra"))
        cls.m_ghost = GroupMember.objects.create(group=cls.group, display_name="Mom")

    # helper methods for creating expenses and checking balances

    def add_expense(self, payer, participants, amount, currency=None):
        """create an expense with equal shares, the same way the create view does"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=payer, logged_by=self.user,
            amount=Decimal(amount), currency=currency or self.group.currency,
            date=date(2026, 10, 20), description="Test expense")
        members = sorted(participants, key=lambda m: m.id)
        shares = split_equal(expense.amount, len(members))
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=share)
            for member, share in zip(members, shares))
        return expense

    def balances(self):
        return group_balances(self.group)

    def assert_sums_to_zero_per_currency(self, balances):
        """the docstring invariant: per currency, member balances sum to 0"""
        per_currency = defaultdict(Decimal)
        for inner in balances.values():
            for currency, amount in inner.items():
                per_currency[currency] += amount
        self.assertEqual(per_currency, {currency: Decimal('0') for currency in per_currency})

    # the actual tests from here onwards

    def test_equal_split(self):
        """90.00 EUR paid by m_user and split three ways: payer +60, the others -30 each"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.assertEqual(self.balances(), {
            self.m_user.id: {'EUR': Decimal('60.00')},
            self.m_friend.id: {'EUR': Decimal('-30.00')},
            self.m_ghost.id: {'EUR': Decimal('-30.00')},
        })

    def test_uneven_remainder_keeps_invariant(self):
        """100.00 among 3 leaves a one-cent remainder; per currency the balances still sum to 0"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '100.00')
        # expected values come from the actual shares, so this doesn't depend
        # on which member the extra cent landed on
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        balances = self.balances()
        self.assertEqual(balances, {
            self.m_user.id: {'EUR': Decimal('100.00') - shares[self.m_user.id]},
            self.m_friend.id: {'EUR': -shares[self.m_friend.id]},
            self.m_ghost.id: {'EUR': -shares[self.m_ghost.id]},
        })
        self.assert_sums_to_zero_per_currency(balances)

    def test_two_currencies_never_mix(self):
        """an EUR expense and an IDR expense: two inner-dict keys, never combined"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.add_expense(self.m_friend, [self.m_user, self.m_friend, self.m_ghost],
                         '150000.00', currency='IDR')
        balances = self.balances()
        self.assertEqual(balances, {
            self.m_user.id: {'EUR': Decimal('60.00'), 'IDR': Decimal('-50000.00')},
            self.m_friend.id: {'EUR': Decimal('-30.00'), 'IDR': Decimal('100000.00')},
            self.m_ghost.id: {'EUR': Decimal('-30.00'), 'IDR': Decimal('-50000.00')},
        })
        self.assert_sums_to_zero_per_currency(balances)

    def test_member_with_no_expenses(self):
        """a member who never paid nor owed is still a key, with an empty inner dict"""
        m_newbie = GroupMember.objects.create(group=self.group, user=make_user("rika@gmail.com", "Rika"))
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        balances = self.balances()
        self.assertIn(m_newbie.id, balances)
        self.assertEqual(balances[m_newbie.id], {})

    def test_payer_who_is_not_a_participant(self):
        """payer owes nothing but paid everything: their balance is the full amount"""
        self.add_expense(self.m_user, [self.m_friend, self.m_ghost], '50.00')
        self.assertEqual(self.balances(), {
            self.m_user.id: {'EUR': Decimal('50.00')},
            self.m_friend.id: {'EUR': Decimal('-25.00')},
            self.m_ghost.id: {'EUR': Decimal('-25.00')},
        })

    def test_soft_deleted_expense_excluded(self):
        """expense with deleted_at set: as if it never happened"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        deleted = self.add_expense(self.m_friend, [self.m_user, self.m_friend], '30.00')
        deleted.deleted_at = timezone.now()
        deleted.save()
        self.assertEqual(self.balances(), {
            self.m_user.id: {'EUR': Decimal('45.00')},
            self.m_friend.id: {'EUR': Decimal('-45.00')},
            self.m_ghost.id: {},
        })

    def test_other_groups_expenses_dont_leak(self):
        """an expense in another group changes nothing in this group's balances"""
        # same user in both groups: two member rows, only one of which belongs here
        other = ExpenseGroup.objects.create(name="Flat", currency="EUR", created_by=self.user)
        rika = make_user("rika@gmail.com", "Rika")
        m_here = GroupMember.objects.create(group=self.group, user=rika)
        m_there = GroupMember.objects.create(group=other, user=rika)
        # must create expense manually as add_expense() use self.group
        expense = GroupExpense.objects.create(
            group=other, payer=m_there, logged_by=self.user,
            amount=Decimal('100.00'), date=date(2026, 10, 20), description="Theirs")
        GroupExpenseShare.objects.create(expense=expense, member=m_there, share=Decimal('100.00'))
        self.add_expense(self.m_user, [self.m_user, m_here], '40.00')
        self.assertEqual(self.balances(), {
            self.m_user.id: {'EUR': Decimal('20.00')},
            self.m_friend.id: {},
            self.m_ghost.id: {},
            m_here.id: {'EUR': Decimal('-20.00')},
        })

    def test_accumulates_across_expenses_in_same_currency(self):
        """two live EUR expenses: each member's balance sums both, so the Σ is exercised"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.add_expense(self.m_friend, [self.m_user, self.m_friend, self.m_ghost], '60.00')
        # m_user paid 90 and owes 30+20, m_friend paid 60 and owes 30+20, m_ghost owes 30+20
        balances = self.balances()
        self.assertEqual(balances, {
            self.m_user.id: {'EUR': Decimal('40.00')},
            self.m_friend.id: {'EUR': Decimal('10.00')},
            self.m_ghost.id: {'EUR': Decimal('-50.00')},
        })
        self.assert_sums_to_zero_per_currency(balances)

    def test_left_member_with_history_keeps_balance(self):
        """contract says any status: leaving doesn't erase a member's ledger history"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        before = self.balances()
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        after = self.balances()
        self.assertIn(self.m_friend.id, after)
        self.assertEqual(after, before)

    def test_left_member_without_history_is_empty(self):
        """LEFT member who never paid nor owed: still a key, empty inner dict"""
        self.add_expense(self.m_user, [self.m_user, self.m_ghost], '90.00')
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        balances = self.balances()
        self.assertIn(self.m_friend.id, balances)
        self.assertEqual(balances[self.m_friend.id], {})

    def test_partial_currency_coverage(self):
        """in a two-currency group, a member only gets keys for currencies they touched"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        self.add_expense(self.m_friend, [self.m_friend, self.m_ghost], '60000.00', currency='IDR')
        self.assertEqual(self.balances(), {
            self.m_user.id: {'EUR': Decimal('45.00')},  # no IDR key
            self.m_friend.id: {'EUR': Decimal('-45.00'), 'IDR': Decimal('30000.00')},
            self.m_ghost.id: {'IDR': Decimal('-30000.00')},  # no EUR key
        })

    def test_zero_balance_in_touched_currency_is_kept(self):
        """payer is also the sole participant: net 0.00 in EUR, and the key stays"""
        self.add_expense(self.m_user, [self.m_user], '90.00')
        self.assertEqual(self.balances(), {
            self.m_user.id: {'EUR': Decimal('0.00')},
            self.m_friend.id: {},
            self.m_ghost.id: {},
        })

    def test_group_with_no_expenses(self):
        """empty ledger: every member is a key, no currency anywhere"""
        other = ExpenseGroup.objects.create(name="Flat", currency="EUR", created_by=self.user)
        m_rika = GroupMember.objects.create(group=other, user=make_user("rika@gmail.com", "Rika"))
        m_own = GroupMember.objects.create(group=other, user=self.user)
        self.assertEqual(group_balances(other), {
            m_rika.id: {},
            m_own.id: {},
        })


class WhoOwesWhomTest(TestCase):
    """who_owes_whom() derives payments from group_balances() output"""

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)
        cls.m_user = GroupMember.objects.create(group=cls.group, user=cls.user)
        cls.m_friend = GroupMember.objects.create(
            group=cls.group, user=make_user("putra@gmail.com", "Putra"))
        cls.m_ghost = GroupMember.objects.create(group=cls.group, display_name="Mom")

    def add_expense(self, payer, participants, amount, currency=None):
        """create an expense with equal shares, the same way the create view does"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=payer, logged_by=self.user,
            amount=Decimal(amount), currency=currency or self.group.currency,
            date=date(2026, 10, 20), description="Test expense")
        members = sorted(participants, key=lambda m: m.id)
        shares = split_equal(expense.amount, len(members))
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=share)
            for member, share in zip(members, shares))
        return expense

    # most tests feed literal balance dicts: no expenses, no DB —
    # only the end-to-end test at the bottom builds real rows

    def test_two_members_one_transfer(self):
        """the two-person case: A +50.00 EUR, B -50.00 EUR -> exactly one transfer, B to A"""
        balances = {1: {'EUR': Decimal('50.00')}, 2: {'EUR': Decimal('-50.00')}}
        self.assertEqual(who_owes_whom(balances), [
            Transfer(2, 1, 'EUR', Decimal('50.00')),
        ])

    def test_one_creditor_two_debtors(self):
        """the equal-split shape: payer +60, two others -30 each -> two transfers to the payer"""
        balances = {1: {'EUR': Decimal('60.00')},
                    2: {'EUR': Decimal('-30.00')},
                    3: {'EUR': Decimal('-30.00')}}
        # the two debts tie at 30, so member id ascending decides who pays first
        self.assertEqual(who_owes_whom(balances), [
            Transfer(2, 1, 'EUR', Decimal('30.00')),
            Transfer(3, 1, 'EUR', Decimal('30.00')),
        ])

    def test_one_debtor_two_creditors(self):
        """mirror case: one member owes 60, two are owed 30 each"""
        balances = {1: {'EUR': Decimal('-60.00')},
                    2: {'EUR': Decimal('30.00')},
                    3: {'EUR': Decimal('30.00')}}
        self.assertEqual(who_owes_whom(balances), [
            Transfer(1, 2, 'EUR', Decimal('30.00')),
            Transfer(1, 3, 'EUR', Decimal('30.00')),
        ])

    def test_everyone_settles_exactly(self):
        """messier balances: each member sends exactly their debt and receives exactly their credit"""
        balances = {1: {'EUR': Decimal('190.00')},
                    2: {'EUR': Decimal('20.00')},
                    3: {'EUR': Decimal('-70.00')},
                    4: {'EUR': Decimal('-140.00')}}
        # creditor 1 shrinks to 50 but stays at the front; debtor 3 survives
        # with 20 left and finishes against creditor 2
        transfers = who_owes_whom(balances)
        self.assertEqual(transfers, [
            Transfer(4, 1, 'EUR', Decimal('140.00')),
            Transfer(3, 1, 'EUR', Decimal('50.00')),
            Transfer(3, 2, 'EUR', Decimal('20.00')),
        ])
        sent, received = defaultdict(Decimal), defaultdict(Decimal)
        for t in transfers:
            sent[t.from_member] += t.amount
            received[t.to_member] += t.amount
        for member, inner in balances.items():
            amount = inner['EUR']
            self.assertEqual(sent[member], max(-amount, Decimal('0')))
            self.assertEqual(received[member], max(amount, Decimal('0')))

    def test_currencies_settled_independently(self):
        """an IDR debt never pays an EUR credit, even when that would be convenient"""
        # member 1 is owed only IDR; the tempting shortcut would let 2's EUR
        # debt pay member 1 directly — instead 3 settles one leg in each currency
        balances = {1: {'IDR': Decimal('50000.00')},
                    2: {'EUR': Decimal('-50.00')},
                    3: {'EUR': Decimal('50.00'), 'IDR': Decimal('-50000.00')}}
        self.assertEqual(who_owes_whom(balances), [
            Transfer(2, 3, 'EUR', Decimal('50.00')),
            Transfer(3, 1, 'IDR', Decimal('50000.00')),
        ])

    def test_settled_members_produce_no_transfers(self):
        """zero balances (kept 0.00 keys), empty dicts, and a fully settled group all give []"""
        settled = {1: {'EUR': Decimal('0.00')}, 2: {},
                   3: {'EUR': Decimal('0.00'), 'IDR': Decimal('0.00')}}
        self.assertEqual(who_owes_whom(settled), [])
        # a zero key among real debts neither adds transfers nor changes them
        mixed = {1: {'EUR': Decimal('60.00')},
                 2: {'EUR': Decimal('-60.00')},
                 3: {'EUR': Decimal('0.00')}}
        self.assertEqual(who_owes_whom(mixed), [
            Transfer(2, 1, 'EUR', Decimal('60.00')),
        ])

    def test_from_group_balances_end_to_end(self):
        """chain add_expense -> group_balances -> who_owes_whom on real rows"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        transfers = who_owes_whom(group_balances(self.group))
        # m_friend and m_ghost tie at -30 each, so member id ascending orders them
        first, second = sorted([self.m_friend.id, self.m_ghost.id])
        self.assertEqual(transfers, [
            Transfer(first, self.m_user.id, 'EUR', Decimal('30.00')),
            Transfer(second, self.m_user.id, 'EUR', Decimal('30.00')),
        ])


class GroupExpenseEditDeleteTest(GroupExpenseViewTestBase):
    """edit regenerates shares, delete is soft, balances never double-count"""

    def make_expense(self, payer, participants, amount='90.00', **kwargs):
        """expense with equal shares, the way the create view builds them"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=payer, logged_by=self.user,
            amount=Decimal(amount), date=date(2026, 10, 20),
            description="Dinner", **kwargs)
        members = sorted(participants, key=lambda m: m.id)
        shares = split_equal(expense.amount, len(members))
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=share)
            for member, share in zip(members, shares))
        return expense

    def detail_url(self, expense):
        return reverse('split:expense-retrieveupdatedelete',
                       kwargs={'group_id': self.group.id, 'id': expense.id})

    # retrieve

    def test_retrieve_existing_expense(self):
        """GET on the detail url: 200 with the expense's fields, split hidden"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.get(self.detail_url(expense))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data.keys()), {
            'id', 'group', 'amount', 'currency', 'date', 'description',
            'category', 'payer', 'split_mode', 'items', 'shares',
            'tax', 'service',
            'logged_by', 'created_at', 'updated_at'})
        self.assertEqual(response.data['amount'], '90.00')
        self.assertEqual(response.data['description'], "Dinner")
        self.assertEqual(response.data['payer'], self.m_user.id)

    # edit

    def test_edit_amount_resplits_shares(self):
        """PATCH amount 90->60: exactly three fresh shares of 20, no orphans left"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.patch(self.detail_url(expense), {"amount": "60.00"}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['tax'], '0.00')
        self.assertEqual(response.data['service'], '0.00')
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('20.00'),
            self.m_friend.id: Decimal('20.00'),
            self.m_ghost.id: Decimal('20.00')})

    def test_edit_participants_replaces_shares(self):
        """PATCH split EQUAL [m_user, m_friend]: m_ghost's share gone, two shares of 45"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "EQUAL",
                      "participants": [self.m_user.id, self.m_friend.id]}}, format='json')
        self.assertEqual(response.status_code, 200)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('45.00'),
            self.m_friend.id: Decimal('45.00')})

    def test_edit_amount_only_keeps_participants(self):
        """PATCH {'amount': ...} without participants: re-split across the current three"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        before = set(GroupExpenseShare.objects.values_list('member', flat=True))
        response = self.client.patch(self.detail_url(expense), {"amount": "60.00"}, format='json')
        self.assertEqual(response.status_code, 200)
        after = set(GroupExpenseShare.objects.values_list('member', flat=True))
        self.assertEqual(after, before)
        self.assertEqual(GroupExpenseShare.objects.count(), 3)

    def test_edit_returns_updated_expense(self):
        """200 with the new values, and split still hidden from the response"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.patch(self.detail_url(expense), {
            "amount": "60.00", "description": "Lunch"}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data.keys()), {
            'id', 'group', 'amount', 'currency', 'date', 'description',
            'category', 'payer', 'split_mode', 'items', 'shares',
            'tax', 'service',
            'logged_by', 'created_at', 'updated_at'})
        self.assertEqual(response.data['amount'], '60.00')
        self.assertEqual(response.data['description'], "Lunch")

    def test_put_full_update(self):
        """PUT replaces the whole expense: the split regenerates the shares fully"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.put(self.detail_url(expense), {
            "amount": "30.00", "date": "2026-10-21", "description": "Taxi",
            "payer": self.m_user.id,
            "split": {"mode": "EQUAL",
                      "participants": [self.m_user.id, self.m_friend.id]}}, format='json')
        self.assertEqual(response.status_code, 200)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('15.00'),
            self.m_friend.id: Decimal('15.00')})
        # PUT without a split is allowed: split is optional in every verb,
        # and the shares from the PUT above stay as they are
        response = self.client.put(self.detail_url(expense), {
            "amount": "30.00", "date": "2026-10-21", "description": "Taxi",
            "payer": self.m_user.id}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(GroupExpenseShare.objects.count(), 2)

    def test_edit_validates_like_create(self):
        """bad payer/participant/amount on edit: 400, expense and its shares untouched"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        url = self.detail_url(expense)
        # payer from another group, and a non-positive amount, both rejected
        response = self.client.patch(url, {"payer": self.m_other.id}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('payer', response.data)
        response = self.client.patch(url, {"amount": "0"}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('amount', response.data)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('90.00'))
        self.assertEqual(expense.payer, self.m_user)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('30.00'),
            self.m_friend.id: Decimal('30.00'),
            self.m_ghost.id: Decimal('30.00')})

    def test_edit_rejects_participants_from_another_group(self):
        """participants from another group, or who left: 400, shares untouched"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        url = self.detail_url(expense)
        response = self.client.patch(url, {
            "split": {"mode": "EQUAL",
                      "participants": [self.m_user.id, self.m_other.id]}}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.m_ghost.status = GroupMember.Status.LEFT
        self.m_ghost.save()
        response = self.client.patch(url, {
            "split": {"mode": "EQUAL",
                      "participants": [self.m_user.id, self.m_ghost.id]}}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('30.00'),
            self.m_friend.id: Decimal('30.00'),
            self.m_ghost.id: Decimal('30.00')})

    def test_any_member_can_edit_not_just_payer(self):
        """m_friend edits an expense m_user paid and logged: allowed, 200"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.client.force_authenticate(user=self.friend)
        response = self.client.patch(self.detail_url(expense), {"amount": "60.00"}, format='json')
        self.assertEqual(response.status_code, 200)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('60.00'))
        self.assertEqual(GroupExpenseShare.objects.count(), 3)

    def test_edit_payer_moves_balance_not_shares(self):
        """swap payer: shares stay 30/30/30, but the +60 flips to the new payer"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.patch(self.detail_url(expense), {"payer": self.m_friend.id}, format='json')
        self.assertEqual(response.status_code, 200)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('30.00'),
            self.m_friend.id: Decimal('30.00'),
            self.m_ghost.id: Decimal('30.00')})
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('-30.00')},
            self.m_friend.id: {'EUR': Decimal('60.00')},
            self.m_ghost.id: {'EUR': Decimal('-30.00')}})

    def test_access_mirrors_create(self):
        """outsider 404, member who left 404, unauthenticated 401 on GET, PATCH and DELETE"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        url = self.detail_url(expense)

        # non-member reading, updating & deleting a group expense returns 404
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {"amount": "1.00"}, format='json').status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)

        # member who left reading, updating & deleting a group expense returns 404
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {"amount": "1.00"}, format='json').status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)

        # unauthenticated user reading, updating & deleting a group expense returns 401
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.patch(url, {"amount": "1.00"}, format='json').status_code, 401)
        self.assertEqual(self.client.delete(url).status_code, 401)

        # none of the DELETE attempts soft-deleted anything
        expense.refresh_from_db()
        self.assertIsNone(expense.deleted_at)

    def test_unverified_email_rejected(self):
        """unverified email: 403 on retrieve, edit and delete, nothing changed"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        url = self.detail_url(expense)
        self.friend.is_verified = False
        self.friend.save()
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        client.force_authenticate(user=self.friend)
        self.assertEqual(client.get(url).status_code, 403)
        self.assertEqual(client.patch(url, {"amount": "1.00"}, format='json').status_code, 403)
        self.assertEqual(client.delete(url).status_code, 403)
        expense.refresh_from_db()
        self.assertIsNone(expense.deleted_at)

    def test_other_group_expense_id_not_reachable(self):
        """member of both groups: the other group's expense id under this group's url 404s"""
        both = make_user("rika@gmail.com", "Rika")
        GroupMember.objects.create(group=self.group, user=both)
        GroupMember.objects.create(group=self.other_group, user=both)
        theirs = GroupExpense.objects.create(
            group=self.other_group, payer=self.m_other, logged_by=self.outsider,
            amount=Decimal('10.00'), date=date(2026, 10, 20), description="Theirs")
        url = reverse('split:expense-retrieveupdatedelete',
                      kwargs={'group_id': self.group.id, 'id': theirs.id})
        self.client.force_authenticate(user=both)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {"amount": "1.00"}, format='json').status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)

    def test_edit_rolls_back_when_share_regeneration_fails(self):
        """bulk_create blows up mid-edit: amount unchanged AND the old shares still intact"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        # assertLogs replaces django.request's AdminEmailHandler, whose traceback rendering
        # crashes on this Django/Python combo for any 5xx response
        with patch('split.views.GroupExpenseShare.objects.bulk_create', side_effect=APIException("boom")), \
                self.assertLogs('django.request', level='ERROR'):
            response = self.client.patch(self.detail_url(expense), {"amount": "60.00"}, format='json')
        self.assertEqual(response.status_code, 500)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('90.00'))
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('30.00'),
            self.m_friend.id: Decimal('30.00'),
            self.m_ghost.id: Decimal('30.00')})

    def test_logged_by_stays_creator_on_edit(self):
        """editing doesn't re-log: logged_by keeps pointing at the original user"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.client.force_authenticate(user=self.friend)
        self.client.patch(self.detail_url(expense), {"amount": "60.00"}, format='json')
        expense.refresh_from_db()
        self.assertEqual(expense.logged_by, self.user)

    # delete

    def test_delete_is_soft(self):
        """DELETE -> 204, but the row and its shares still exist with deleted_at set"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.delete(self.detail_url(expense))
        self.assertEqual(response.status_code, 204)
        expense.refresh_from_db()
        self.assertIsNotNone(expense.deleted_at)
        self.assertEqual(GroupExpense.objects.count(), 1)  # the row itself survived
        self.assertEqual(GroupExpenseShare.objects.count(), 3)  # so did its shares

    def test_any_member_can_delete_not_just_payer(self):
        """m_friend deletes an expense m_user paid and logged: allowed, 204, soft"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.client.force_authenticate(user=self.friend)
        response = self.client.delete(self.detail_url(expense))
        self.assertEqual(response.status_code, 204)
        expense.refresh_from_db()
        self.assertIsNotNone(expense.deleted_at)

    def test_deleted_expense_gone_from_api(self):
        """after the delete: GET, PATCH and DELETE on the same URL all 404"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        url = self.detail_url(expense)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {"amount": "1.00"}, format='json').status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)

    # balance integration, the plan's explicit ask for this step

    def test_balances_after_edit(self):
        """90 split three ways (+60/-30/-30), edit to 60 -> +40/-20/-20, no double-count"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.client.patch(self.detail_url(expense), {"amount": "60.00"}, format='json')
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('40.00')},
            self.m_friend.id: {'EUR': Decimal('-20.00')},
            self.m_ghost.id: {'EUR': Decimal('-20.00')}})

    def test_balances_after_delete(self):
        """two expenses, DELETE one through the endpoint -> balances as if only the other existed"""
        self.make_expense(self.m_user, [self.m_user, self.m_friend], '100.00')
        deleted = self.make_expense(self.m_friend, [self.m_user, self.m_friend], '60.00')
        self.assertEqual(self.client.delete(self.detail_url(deleted)).status_code, 204)
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('50.00')},
            self.m_friend.id: {'EUR': Decimal('-50.00')},
            self.m_ghost.id: {}})


class ReceiptTestBase(GroupExpenseViewTestBase):
    """
    shared by the receipt file tests and the receipt read tests:
    an EQUAL expense with its receipt URL, upload/disk helpers, and
    MEDIA_ROOT pointed at a throwaway directory for the whole class,
    so no test file ever lands in the repo's media/ directory.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()    # must first call super
        cls.media_root = tempfile.mkdtemp()     # create throwaway directory
        # for cleanup: promise to remove the throwaway dir
        cls.addClassCleanup(shutil.rmtree, cls.media_root, ignore_errors=True)
        cls.enterClassContext(override_settings(MEDIA_ROOT=cls.media_root))

    def setUp(self):
        super().setUp()
        self.expense = GroupExpense.objects.create(
            group=self.group, payer=self.m_user, logged_by=self.user,
            amount=Decimal('90.00'), date=date(2026, 10, 20), description="Dinner")
        self.url = reverse('split:expense-receipt',
                           kwargs={'group_id': self.group.id, 'id': self.expense.id})

    def upload(self, name='receipt.jpg', content=b'jpeg-bytes'):
        return self.client.post(
            self.url, {'file': SimpleUploadedFile(name, content)},
            format='multipart')

    def disk_path(self):
        """absolute path of the expense's stored receipt file"""
        return os.path.join(settings.MEDIA_ROOT, self.expense.receipt.name)


class ReceiptViewTest(ReceiptTestBase):
    """receipt upload/download/delete on one expense"""

    def test_upload_stores_file_and_sets_field(self):
        # the expense is EQUAL-split: receipts are allowed on any mode
        response = self.upload()
        self.assertEqual(response.status_code, 201)
        self.expense.refresh_from_db()
        self.assertTrue(self.expense.receipt)
        name = self.expense.receipt.name
        self.assertTrue(name.startswith(
            f'receipts/group_{self.group.id}/expense_{self.expense.id}/'))
        self.assertTrue(name.endswith('.jpg'))
        self.assertTrue(os.path.exists(os.path.join(settings.MEDIA_ROOT, name)))

    def test_upload_accepts_every_allowed_extension(self):
        # only jpg was exercised by the other happy paths; the whitelist
        # also admits jpeg, png and webp, and each replaces the last
        for name in ('receipt.jpeg', 'receipt.png', 'receipt.webp'):
            response = self.upload(name=name)
            self.assertEqual(response.status_code, 201, name)
        self.expense.refresh_from_db()
        self.assertTrue(self.expense.receipt.name.endswith('.webp'))

    def test_upload_lowercases_the_extension(self):
        # phones often send uppercase names: .JPG passes the whitelist
        # (FileExtensionValidator lowercases) and stores as .jpg
        # (receipt_upload_path lowercases)
        response = self.upload(name='receipt.JPG')
        self.assertEqual(response.status_code, 201)
        self.expense.refresh_from_db()
        self.assertTrue(self.expense.receipt.name.endswith('.jpg'))

    def test_client_filename_never_reaches_disk(self):
        # pins the safety claim on receipt_upload_path: only the
        # validated suffix survives, so a hostile name cannot escape
        # the expense's receipt directory
        response = self.upload(name='../../escape.jpg')
        self.assertEqual(response.status_code, 201)
        self.expense.refresh_from_db()
        name = self.expense.receipt.name
        self.assertTrue(name.startswith(
            f'receipts/group_{self.group.id}/expense_{self.expense.id}/'))
        self.assertNotIn('..', name)
        self.assertNotIn('escape', name)

    def test_reupload_replaces_the_old_file(self):
        self.upload(name='first.jpg', content=b'first')
        self.expense.refresh_from_db()
        old_path = self.disk_path()

        response = self.upload(name='second.png', content=b'second')

        self.assertEqual(response.status_code, 201)
        self.assertFalse(os.path.exists(old_path))
        self.expense.refresh_from_db()
        self.assertTrue(self.expense.receipt.name.endswith('.png'))
        with open(self.disk_path(), 'rb') as f:
            self.assertEqual(f.read(), b'second')

    def test_upload_rejects_disallowed_extensions(self):
        for name in ('receipt.heic', 'receipt.gif', 'receipt.pdf'):
            response = self.upload(name=name)
            self.assertEqual(response.status_code, 400, name)
            self.assertIn('file', response.data)
        self.expense.refresh_from_db()
        self.assertFalse(self.expense.receipt)

    def test_upload_rejects_files_over_8mb(self):
        response = self.upload(content=b'x' * (8 * 1024 * 1024 + 1))
        self.assertEqual(response.status_code, 400)
        self.assertIn('file', response.data)
        self.expense.refresh_from_db()
        self.assertFalse(self.expense.receipt)

    def test_upload_without_file_part_is_400(self):
        # the basic required-field contract: multipart body with no
        # file key at all
        response = self.client.post(self.url, {}, format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('file', response.data)
        self.expense.refresh_from_db()
        self.assertFalse(self.expense.receipt)

    def test_upload_accepts_exactly_8mb(self):
        # the size check is a strict >, so the boundary itself passes;
        # only the rejected side (8MB + 1) was pinned before
        response = self.upload(content=b'x' * (8 * 1024 * 1024))
        self.assertEqual(response.status_code, 201)
        self.expense.refresh_from_db()
        self.assertTrue(self.expense.receipt)

    def test_upload_rejects_empty_file(self):
        # allow_empty_file=False on the serializer: a 0-byte upload is
        # broken data, not a receipt
        response = self.upload(content=b'')
        self.assertEqual(response.status_code, 400)
        self.assertIn('file', response.data)
        self.expense.refresh_from_db()
        self.assertFalse(self.expense.receipt)

    def test_delete_removes_file_and_field(self):
        self.upload()
        self.expense.refresh_from_db()
        path = self.disk_path()

        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(os.path.exists(path))
        self.expense.refresh_from_db()
        self.assertFalse(self.expense.receipt)

    def test_delete_without_receipt_is_404(self):
        self.assertEqual(self.client.delete(self.url).status_code, 404)

    def test_download_streams_the_stored_bytes(self):
        self.upload(name='receipt.jpg', content=b'jpeg-bytes')
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'jpeg-bytes')
        self.assertEqual(response['Content-Type'], 'image/jpeg')

    def test_download_content_type_matches_the_extension(self):
        # FileResponse (a response that sends the file in pieces instead
        # of all at once) guesses the Content-Type header from the stored
        # file's ending. Pinned for every format the whitelist admits
        for name, content_type in (('receipt.jpg', 'image/jpeg'),
                                   ('receipt.png', 'image/png'),
                                   ('receipt.webp', 'image/webp')):
            with self.subTest(name=name):
                self.upload(name=name)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], content_type)

    def test_download_returns_404_when_the_file_is_missing_on_disk(self):
        # field set but file removed behind Django's back: same answer
        # as no receipt at all, never a 500
        self.upload()
        self.expense.refresh_from_db()
        os.remove(self.disk_path())
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_delete_repairs_a_field_left_without_a_file(self):
        # DELETE on the same broken state: FileSystemStorage.delete
        # ignores a missing file, so the field is cleared and the next
        # GET is a plain no-receipt 404
        self.upload()
        self.expense.refresh_from_db()
        os.remove(self.disk_path())
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.expense.refresh_from_db()
        self.assertFalse(self.expense.receipt)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_download_without_receipt_is_404(self):
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_soft_deleted_expense_404s_on_all_verbs(self):
        self.upload()
        self.expense.deleted_at = timezone.now()
        self.expense.save(update_fields=['deleted_at'])
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.upload().status_code, 404)
        self.assertEqual(self.client.delete(self.url).status_code, 404)

    def test_expense_of_another_group_is_404_even_with_its_id(self):
        other = GroupExpense.objects.create(
            group=self.other_group, payer=self.m_other, logged_by=self.outsider,
            amount=Decimal('10.00'), date=date(2026, 10, 20), description="Flat")
        url = reverse('split:expense-receipt',
                      kwargs={'group_id': self.group.id, 'id': other.id})
        response = self.client.post(
            url, {'file': SimpleUploadedFile('receipt.jpg', b'x')}, format='multipart')
        self.assertEqual(response.status_code, 404)

    def test_mode_switch_patch_keeps_the_receipt(self):
        self.upload()
        url = reverse('split:expense-retrieveupdatedelete',
                      kwargs={'group_id': self.group.id, 'id': self.expense.id})
        response = self.client.patch(url, {
            'split': {'mode': 'EXACT', 'shares': [
                {'member': self.m_user.id, 'amount': '45.00'},
                {'member': self.m_friend.id, 'amount': '45.00'}]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.expense.refresh_from_db()
        self.assertTrue(self.expense.receipt)
        self.assertTrue(os.path.exists(self.disk_path()))

    def test_any_active_member_can_upload_download_delete(self):
        # receipt management is member-wide, like every other write;
        # the positive tests all used the expense's logger, so this
        # pins a different active member instead
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.upload().status_code, 201)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.delete(self.url).status_code, 204)

    def test_non_member_is_404_on_all_verbs(self):
        self.upload()  # a receipt exists, so GET/DELETE would otherwise work
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.upload().status_code, 404)
        self.assertEqual(self.client.delete(self.url).status_code, 404)

    def test_unauthenticated_is_401_on_all_verbs(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.upload().status_code, 401)
        self.assertEqual(self.client.delete(self.url).status_code, 401)

    def test_unverified_email_is_403_on_all_verbs(self):
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        self.friend.is_verified = False
        self.friend.save()
        client.force_authenticate(user=self.friend)
        self.assertEqual(client.get(self.url).status_code, 403)
        response = client.post(
            self.url, {'file': SimpleUploadedFile('receipt.jpg', b'x')}, format='multipart')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(client.delete(self.url).status_code, 403)


class ReceiptReadTest(ReceiptTestBase):
    """
    the receipt read endpoint: the vision model is always mocked
    (patch('split.services.OpenAI')), so no test talks to the real API
    """

    def setUp(self):
        super().setUp()
        self.upload()  # the read needs a stored receipt
        self.read_url = reverse('split:expense-receipt-read',
                                kwargs={'group_id': self.group.id, 'id': self.expense.id})

    def read(self, payload=None, raw_output=None, upstream_error=None):
        """
        we mock the model for the POST read endpoint.
        payload becomes the model's JSON output, 
        raw_output is used as the output text as-is,
        pstream_error is raised instead of answering.
        Returns (response, mocked client class).
        """
        with patch('split.services.OpenAI') as client_cls:
            create = client_cls.return_value.responses.create
            if upstream_error is not None:
                create.side_effect = upstream_error
            else:
                model_response = MagicMock()
                model_response.output_text = (raw_output if raw_output is not None
                                              else json.dumps(payload))
                create.return_value = model_response
            response = self.client.post(self.read_url)
        return response, client_cls

    def llm_payload(self, **overrides):
        """a plausible model answer: IDR restaurant lines, numbers not
        strings, and a stated total that is deliberately wrong"""
        payload = {
            'items': [{'name': 'Nasi goreng', 'amount': 37500},
                      {'name': 'Es teh', 'amount': 8000}],
            'tax': 910, 'service': 1000, 'total': 999999,
        }
        payload.update(overrides)
        return payload
    
    # the actual tests from here onwards

    def test_read_returns_the_itemized_prefill(self):
        response, _ = self.read(self.llm_payload())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            'items': [{'name': 'Nasi goreng', 'amount': '37500.00'},
                      {'name': 'Es teh', 'amount': '8000.00'}],
            'tax': '910.00', 'service': '1000.00',
            # recomputed: the model's stated 999999 is ignored
            'total': '47410.00'})
        # the model cannot know who ate what
        self.assertNotIn('participants', response.data['items'][0])

    def test_read_normalizes_string_amounts(self):
        payload = {'items': [{'name': 'Kopi', 'amount': '12000'}],
                   'tax': '550.5'}
        response, _ = self.read(payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['items'][0]['amount'], '12000.00')
        self.assertEqual(response.data['tax'], '550.50')

    def test_read_without_tax_and_service(self):
        payload = {'items': [{'name': 'Bakso', 'amount': 25000}]}
        response, _ = self.read(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['tax'])
        self.assertIsNone(response.data['service'])
        self.assertEqual(response.data['total'], '25000.00')

    def test_quantity_line_stays_one_item_with_the_line_total(self):
        # contract for quantity lines (e.g. "2 x Es teh"): 
        # one item, the line's total, quantity in the name.
        # Never expanded per unit.
        # A line total may not divide by its quantity to the cent, 
        # sharing a multi-unit line is what participants are for
        payload = {'items': [{'name': 'Es teh x2', 'amount': 16000},
                             {'name': 'Nasi goreng', 'amount': 37500}],
                   'tax': 1075}
        response, _ = self.read(payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['items'][0],
                         {'name': 'Es teh x2', 'amount': '16000.00'})
        self.assertEqual(response.data['total'], '54575.00')

    def test_read_saves_nothing(self):
        # the prefill is data for the frontend, not a write: 
        # mode, items and shares are untouched
        self.read(self.llm_payload())
        self.expense.refresh_from_db()
        self.assertEqual(self.expense.split_mode, GroupExpense.SplitMode.EQUAL)
        self.assertEqual(GroupExpenseItem.objects.count(), 0)

    def test_model_receives_the_image(self):
        _, client_cls = self.read(self.llm_payload())
        create = client_cls.return_value.responses.create
        self.assertEqual(create.call_args.kwargs['model'], 'gpt-6-luna')
        content = create.call_args.kwargs['input'][0]['content']
        parts = {part['type']: part for part in content}
        expected_b64 = base64.b64encode(b'jpeg-bytes').decode()
        self.assertEqual(parts['input_image']['image_url'],
                         f'data:image/jpeg;base64,{expected_b64}')
        self.assertIn('receipt', parts['input_text']['text'].lower())

    def test_upstream_error_is_503(self):
        response, _ = self.read(upstream_error=openai.OpenAIError('boom'))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data, {'error': 'AI service unavailable'})

    def test_garbage_json_is_500(self):
        response, _ = self.read(raw_output='not json at all')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.data, {'error': 'Failed to parse AI response'})

    def test_wrong_shape_is_500(self):
        # valid JSON that isn't the contract is as useless as no JSON;
        # None and ['x'] cover top-level JSON that isn't an object
        for payload in ({'items': 'nope'}, {'tax': 100}, {'items': []},
                        {'items': [{'name': 'X'}]}, None, ['x']):
            with self.subTest(payload=payload):
                response, _ = self.read(payload)
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.data, {'error': 'Failed to parse AI response'})

    def test_nan_amount_is_the_clean_500(self):
        # json.loads accepts the non-standard NaN literal, and NaN passes
        # _money's quantize quietly. is_finite is what must catch it
        response, _ = self.read(
            payload={'items': [{'name': 'X', 'amount': float('nan')}]})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.data, {'error': 'Failed to parse AI response'})

    def test_negative_amount_is_the_clean_500(self):
        # receipts can show negative lines (discounts), but items are
        # positive by constraint: a negative prefill line couldn't be
        # submitted through itemized mode anyway, so the read refuses it
        response, _ = self.read(
            self.llm_payload(items=[{'name': 'Discount', 'amount': -5000}]))
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.data, {'error': 'Failed to parse AI response'})

    def test_unparseable_amount_is_the_clean_500(self):
        # '37,500' is the comma form common on Indonesian receipts;
        # both it and plain garbage fail Decimal parsing
        for amount in ('abc', '37,500'):
            with self.subTest(amount=amount):
                response, _ = self.read(
                    self.llm_payload(items=[{'name': 'X', 'amount': amount}]))
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.data, {'error': 'Failed to parse AI response'})

    def test_zero_tax_is_a_string_not_null(self):
        # 0 means "the receipt shows a zero tax line", null means "no
        # such line". Different facts, kept different
        response, _ = self.read(self.llm_payload(tax=0))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['tax'], '0.00')

    def test_data_url_content_type_matches_the_extension(self):
        # the base64 prefix carries the stored extension's MIME type;
        # only image/jpeg was pinned before
        for name, content_type in (('receipt.png', 'image/png'),
                                   ('receipt.webp', 'image/webp')):
            with self.subTest(name=name):
                self.upload(name=name)
                _, client_cls = self.read(self.llm_payload())
                content = client_cls.return_value.responses.create \
                    .call_args.kwargs['input'][0]['content']
                image_url = next(p['image_url'] for p in content
                                 if p['type'] == 'input_image')
                self.assertTrue(
                    image_url.startswith(f'data:{content_type};base64,'),
                    image_url[:40])

    def test_get_on_the_read_url_is_405(self):
        self.assertEqual(self.client.get(self.read_url).status_code, 405)

    def test_throttle_rate_is_30_per_day(self):
        # pins the deployed rate: changing it should be a conscious edit.
        # Known trade: DRF checks throttles before view code runs, so
        # even 404 answers consume read quota.
        self.assertEqual(
            settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['receipt_read'],
            '30/day')

    def test_read_without_receipt_is_404(self):
        self.client.delete(self.url)
        response, _ = self.read(self.llm_payload())
        self.assertEqual(response.status_code, 404)

    def test_read_when_the_file_is_missing_on_disk_is_404(self):
        self.expense.refresh_from_db()
        os.remove(self.disk_path())
        response, _ = self.read(self.llm_payload())
        self.assertEqual(response.status_code, 404)

    def test_read_on_soft_deleted_expense_is_404(self):
        self.expense.deleted_at = timezone.now()
        self.expense.save(update_fields=['deleted_at'])
        response, _ = self.read(self.llm_payload())
        self.assertEqual(response.status_code, 404)

    def test_read_on_nonexistent_group_is_404(self):
        self.read_url = reverse('split:expense-receipt-read',
                                kwargs={'group_id': 999999, 'id': self.expense.id})
        response, _ = self.read(self.llm_payload())
        self.assertEqual(response.status_code, 404)

    def test_non_member_is_404(self):
        self.client.force_authenticate(user=self.outsider)
        response, _ = self.read(self.llm_payload())
        self.assertEqual(response.status_code, 404)

    def test_unauthenticated_is_401(self):
        self.client.force_authenticate(user=None)
        response, _ = self.read(self.llm_payload())
        self.assertEqual(response.status_code, 401)

    def test_unverified_email_is_403(self):
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        self.friend.is_verified = False
        self.friend.save()
        client.force_authenticate(user=self.friend)
        self.assertEqual(client.post(self.read_url).status_code, 403)

    @patch('rest_framework.throttling.ScopedRateThrottle.get_rate')
    def test_second_read_throttled(self, mock):
        cache.clear()
        mock.return_value = '1/day'
        self.assertEqual(self.read(self.llm_payload())[0].status_code, 200)
        self.assertEqual(self.read(self.llm_payload())[0].status_code, 429)


class GroupExpenseExactSplitTest(GroupExpenseViewTestBase):
    """exact split mode through the API"""

    def exact_payload(self, **overrides):
        data = {
            "amount": "60.00",
            "date": "2026-10-20",
            "description": "Dinner",
            "payer": self.m_user.id,
            "split": {"mode": "EXACT", "shares": [
                {"member": self.m_user.id, "amount": "37.50"},
                {"member": self.m_friend.id, "amount": "22.50"}]},
        }
        data.update(overrides)
        return data

    def post_exact(self, **overrides):
        return self.client.post(self.url, self.exact_payload(**overrides), format='json')

    def detail_url(self, expense):
        return reverse('split:expense-retrieveupdatedelete',
                       kwargs={'group_id': self.group.id, 'id': expense.id})

    def make_exact_expense(self):
        """an EXACT-split expense straight into the ORM, 37.50 + 22.50 = 60.00"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=self.m_user, logged_by=self.user,
            amount=Decimal('60.00'), currency="EUR",
            date=date(2026, 10, 20), description="Dinner",
            split_mode=GroupExpense.SplitMode.EXACT)
        GroupExpenseShare.objects.create(expense=expense, member=self.m_user, share=Decimal('37.50'))
        GroupExpenseShare.objects.create(expense=expense, member=self.m_friend, share=Decimal('22.50'))
        return expense

    # create

    def test_create_exact_expense(self):
        """201, shares stored exactly as given, split_mode EXACT in db and response"""
        response = self.post_exact()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['split_mode'], "EXACT")
        expense = GroupExpense.objects.get()
        self.assertEqual(expense.split_mode, GroupExpense.SplitMode.EXACT)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('37.50'),
            self.m_friend.id: Decimal('22.50')})

    def test_payer_does_not_have_to_be_in_exact_shares(self):
        """payer paid, someone else owes it all: a single share, payer absent"""
        response = self.post_exact(split={"mode": "EXACT", "shares": [
            {"member": self.m_friend.id, "amount": "60.00"}]})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(GroupExpenseShare.objects.count(), 1)
        share = GroupExpenseShare.objects.get()
        self.assertEqual(share.member, self.m_friend)
        self.assertEqual(share.share, Decimal('60.00'))

    def test_amount_at_max_digits_as_one_exact_share(self):
        """the biggest storable amount given wholesale to one member"""
        response = self.post_exact(amount="999999999999.99", split={"mode": "EXACT", "shares": [
            {"member": self.m_user.id, "amount": "999999999999.99"}]})
        self.assertEqual(response.status_code, 201)
        expense = GroupExpense.objects.get()
        self.assertEqual(expense.amount, Decimal('999999999999.99'))
        self.assertEqual([s.share for s in expense.shares.all()], [Decimal('999999999999.99')])

    def test_create_without_split_rejected(self):
        """a create body with no split at all: 400, nothing created"""
        payload = self.exact_payload()
        del payload['split']
        response = self.client.post(self.url, payload, format='json')
        self.assertEqual(response.status_code, 400)
        self.assert_nothing_created()

    def test_shares_sum_off_by_a_cent_rejected(self):
        """client arithmetic can be wrong: 37.50 + 22.50 != 60.01 -> 400"""
        response = self.post_exact(amount="60.01")
        self.assertEqual(response.status_code, 400)
        self.assertIn('non_field_errors', response.data)
        self.assert_nothing_created()

    def test_zero_and_negative_share_amounts_rejected(self):
        """min_value=0.01 per share: the other share compensates so Σ still
        equals the amount and only the per-share floor can reject"""
        for share_amount, other_amount in [("0", "60.00"), ("-5.00", "65.00")]:
            with self.subTest(amount=share_amount):
                response = self.post_exact(split={"mode": "EXACT", "shares": [
                    {"member": self.m_user.id, "amount": share_amount},
                    {"member": self.m_friend.id, "amount": other_amount}]})
                self.assertEqual(response.status_code, 400)
                self.assertIn('split', response.data)
                self.assertNotIn('non_field_errors', response.data)
        self.assert_nothing_created()

    def test_duplicate_member_in_shares_rejected(self):
        response = self.post_exact(split={"mode": "EXACT", "shares": [
            {"member": self.m_user.id, "amount": "30.00"},
            {"member": self.m_user.id, "amount": "30.00"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_empty_shares_list_rejected(self):
        """shares: [] is not a valid exact split: 400, nothing created"""
        response = self.post_exact(split={"mode": "EXACT", "shares": []})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_missing_shares_key_rejected(self):
        # exact mode without a shares key at all
        response = self.post_exact(split={"mode": "EXACT"})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_share_member_from_another_group_rejected(self):
        """the member of a share must be an active member of this group"""
        response = self.post_exact(split={"mode": "EXACT", "shares": [
            {"member": self.m_other.id, "amount": "60.00"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_share_member_who_left_rejected(self):
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        response = self.post_exact(split={"mode": "EXACT", "shares": [
            {"member": self.m_friend.id, "amount": "60.00"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_nonexistent_share_member_rejected(self):
        response = self.post_exact(split={"mode": "EXACT", "shares": [
            {"member": 999999, "amount": "60.00"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_share_amount_with_three_decimals_rejected(self):
        """a share is money like the amount itself: decimal_places=2"""
        response = self.post_exact(split={"mode": "EXACT", "shares": [
            {"member": self.m_user.id, "amount": "37.505"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_share_amount_over_max_digits_rejected(self):
        # max_digits=14, decimal_places=2, so at most 12 integer digits per share
        response = self.post_exact(split={"mode": "EXACT", "shares": [
            {"member": self.m_user.id, "amount": "1000000000000.00"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_mode_field_pairing_enforced(self):
        """equal rejects shares, exact rejects participants"""
        response = self.post_exact(split={"mode": "EXACT",
                                          "participants": [self.m_user.id]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        response = self.post_exact(split={"mode": "EQUAL", "shares": [
            {"member": self.m_user.id, "amount": "60.00"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    def test_unknown_mode_rejected(self):
        response = self.post_exact(split={"mode": "ASBUN",
                                          "participants": [self.m_user.id]})
        self.assertEqual(response.status_code, 400)
        self.assertIn('split', response.data)
        self.assert_nothing_created()

    # edit semantics

    def test_amount_change_without_split_rejected(self):
        """the exact amounts can't be trusted to still sum: 400, nothing changed"""
        expense = self.make_exact_expense()
        response = self.client.patch(self.detail_url(expense), {"amount": "50.00"}, format='json')
        self.assertEqual(response.status_code, 400)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('60.00'))
        self.assertEqual(GroupExpenseShare.objects.count(), 2)

    def test_unchanged_amount_update_is_a_noop(self):
        """resending the same amount is not a change: 200, shares untouched"""
        expense = self.make_exact_expense()
        response = self.client.patch(self.detail_url(expense), {
            "amount": "60.00", "description": "Dinner out"}, format='json')
        self.assertEqual(response.status_code, 200)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('37.50'),
            self.m_friend.id: Decimal('22.50')})

    def test_edit_with_new_exact_split(self):
        """amount + matching split together: shares replaced, mode stays EXACT"""
        expense = self.make_exact_expense()
        response = self.client.patch(self.detail_url(expense), {
            "amount": "50.00",
            "split": {"mode": "EXACT", "shares": [
                {"member": self.m_user.id, "amount": "20.00"},
                {"member": self.m_friend.id, "amount": "30.00"}]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['split_mode'], "EXACT")
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('20.00'),
            self.m_friend.id: Decimal('30.00')})

    def test_edit_with_split_only_uses_current_amount(self):
        """PATCH an exact split without amount: the sum is checked against
        the stored amount, matching shares replace the old ones"""
        expense = self.make_exact_expense()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "EXACT", "shares": [
                {"member": self.m_user.id, "amount": "10.00"},
                {"member": self.m_friend.id, "amount": "50.00"}]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['amount'], '60.00')
        self.assertEqual(response.data['split_mode'], "EXACT")
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('60.00'))
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('10.00'),
            self.m_friend.id: Decimal('50.00')})

    def test_split_only_patch_must_sum_to_current_amount(self):
        """PATCH exact shares without amount that don't sum to the stored
        amount: 400, shares untouched"""
        expense = self.make_exact_expense()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "EXACT", "shares": [
                {"member": self.m_user.id, "amount": "10.00"},
                {"member": self.m_friend.id, "amount": "10.00"}]}}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('non_field_errors', response.data)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('60.00'))
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('37.50'),
            self.m_friend.id: Decimal('22.50')})

    def test_put_exact_expense(self):
        """PUT replaces the whole expense: amount, payer and exact shares in one go"""
        expense = self.make_exact_expense()
        url = self.detail_url(expense)
        response = self.client.put(url, {
            "amount": "30.00", "date": "2026-10-21", "description": "Taxi",
            "payer": self.m_user.id,
            "split": {"mode": "EXACT", "shares": [
                {"member": self.m_user.id, "amount": "25.00"},
                {"member": self.m_friend.id, "amount": "5.00"}]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['amount'], '30.00')
        self.assertEqual(response.data['split_mode'], "EXACT")
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('25.00'),
            self.m_friend.id: Decimal('5.00')})
        # PUT without a split is allowed: the amount is unchanged, so the shares stay
        response = self.client.put(url, {
            "amount": "30.00", "date": "2026-10-21", "description": "Taxi",
            "payer": self.m_user.id}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(GroupExpenseShare.objects.count(), 2)
        # PUT that changes the amount without a split is rejected, like PATCH
        response = self.client.put(url, {
            "amount": "40.00", "date": "2026-10-21", "description": "Taxi",
            "payer": self.m_user.id}, format='json')
        self.assertEqual(response.status_code, 400)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('30.00'))
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('25.00'),
            self.m_friend.id: Decimal('5.00')})

    def test_switch_exact_to_equal(self):
        """a split payload can change the mode: shares become an equal split"""
        expense = self.make_exact_expense()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "EQUAL", "participants": [
                self.m_user.id, self.m_friend.id, self.m_ghost.id]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['split_mode'], "EQUAL")
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('20.00'),
            self.m_friend.id: Decimal('20.00'),
            self.m_ghost.id: Decimal('20.00')})

    def test_switch_equal_to_exact(self):
        self.post()  # the base payload: 90.00 split equally three ways
        expense = GroupExpense.objects.get()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "EXACT", "shares": [
                {"member": self.m_user.id, "amount": "70.00"},
                {"member": self.m_ghost.id, "amount": "20.00"}]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['split_mode'], "EXACT")
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('70.00'),
            self.m_ghost.id: Decimal('20.00')})

    # delete

    def test_delete_exact_expense_is_soft(self):
        """DELETE -> 204, but the row and its exact shares survive for reversal"""
        expense = self.make_exact_expense()
        response = self.client.delete(self.detail_url(expense))
        self.assertEqual(response.status_code, 204)
        expense.refresh_from_db()
        self.assertIsNotNone(expense.deleted_at)
        self.assertEqual(GroupExpense.objects.count(), 1)  # the row itself survived
        self.assertEqual(GroupExpenseShare.objects.count(), 2)  # so did its shares

    # integration

    def test_balances_with_exact_split(self):
        """balances work the same for every mode: they come out of the shares either way"""
        self.post_exact()
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('22.50')},  # paid 60.00, owes 37.50
            self.m_friend.id: {'EUR': Decimal('-22.50')},
            self.m_ghost.id: {}})

    def test_shares_always_sum_to_amount_contract(self):
        """the one promise every mode must keep: Σ shares == amount, in every mode"""
        for mode, body in [
                ("EQUAL", {"mode": "EQUAL", "participants": [self.m_user.id, self.m_friend.id]}),
                ("EXACT", {"mode": "EXACT", "shares": [
                    {"member": self.m_user.id, "amount": "41.00"},
                    {"member": self.m_friend.id, "amount": "49.00"}]}),
                ("ITEMIZED", {"mode": "ITEMIZED", "items": [
                    {"name": "Main", "amount": "50.00",
                     "participants": [{"member": self.m_user.id, "weight": "2"},
                                      {"member": self.m_friend.id}]},
                    {"name": "Desert", "amount": "40.00",
                     "participants": [{"member": self.m_friend.id}]}],
                    "tax": "0.00", "service": "0.00"})]:
            with self.subTest(mode=mode):
                response = self.client.post(self.url, self.exact_payload(
                    amount="90.00", split=body), format='json')
                self.assertEqual(response.status_code, 201)
                expense = GroupExpense.objects.get(split_mode=mode)
                self.assertEqual(sum(s.share for s in expense.shares.all()), expense.amount)


class GroupExpenseItemizedSplitTest(GroupExpenseViewTestBase):
    """itemized split mode through the API: an IDR restaurant receipt,
    menu prices in thousands, service 5% and tax 11% on top"""

    def itemized_payload(self, **overrides):
        data = {
            "amount": "104400.00",
            "currency": "IDR",
            "date": "2026-10-20",
            "description": "Dinner",
            "payer": self.m_user.id,
            "split": {"mode": "ITEMIZED", "items": [
                {"name": "Nasi goreng", "amount": "60000.00",
                 "participants": [{"member": self.m_user.id, "weight": "2"},
                                  {"member": self.m_ghost.id}]},
                {"name": "Sate ayam", "amount": "30000.00",
                 "participants": [{"member": self.m_user.id, "weight": "2"},
                                  {"member": self.m_friend.id, "weight": "1"}]},
            ], "tax": "9900.00", "service": "4500.00"},
        }
        data.update(overrides)
        return data

    def post_itemized(self, **overrides):
        return self.client.post(self.url, self.itemized_payload(**overrides), format='json')

    def detail_url(self, expense):
        return reverse('split:expense-retrieveupdatedelete',
                       kwargs={'group_id': self.group.id, 'id': expense.id})

    def make_itemized_expense(self):
        """an ITEMIZED expense straight into the ORM, matching itemized_payload's
        math: subtotals 60000/10000/20000, service 5% and tax 11% on top"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=self.m_user, logged_by=self.user,
            amount=Decimal('104400.00'), currency="IDR",
            date=date(2026, 10, 20), description="Dinner",
            split_mode=GroupExpense.SplitMode.ITEMIZED,
            tax=Decimal('9900.00'), service=Decimal('4500.00'))
        GroupExpenseShare.objects.create(expense=expense, member=self.m_user, share=Decimal('69600'))
        GroupExpenseShare.objects.create(expense=expense, member=self.m_friend, share=Decimal('11600'))
        GroupExpenseShare.objects.create(expense=expense, member=self.m_ghost, share=Decimal('23200'))
        nasi = GroupExpenseItem.objects.create(
            expense=expense, name="Nasi goreng", amount=Decimal('60000'))
        nasi.participants.set([self.m_user, self.m_ghost])
        sate = GroupExpenseItem.objects.create(
            expense=expense, name="Sate ayam", amount=Decimal('30000'))
        sate.participants.set([self.m_user, self.m_friend])
        return expense

    # create

    def test_create_itemized_expense(self):
        """201: shares from the receipt math, items and their participants stored,
        split_mode ITEMIZED in db and response; an omitted weight defaults to 1"""
        response = self.post_itemized()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['split_mode'], "ITEMIZED")
        self.assertEqual(response.data['currency'], "IDR")
        expense = GroupExpense.objects.get()
        self.assertEqual(expense.split_mode, GroupExpense.SplitMode.ITEMIZED)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('69600'),   # 60000 + 3000 service + 6600 tax
            self.m_friend.id: Decimal('11600'), # 10000 + 500 + 1100
            self.m_ghost.id: Decimal('23200')}) # 20000 + 1000 + 2200
        items = {i.name: i for i in GroupExpenseItem.objects.all()}
        self.assertEqual({name: i.amount for name, i in items.items()},
                         {"Nasi goreng": Decimal('60000'), "Sate ayam": Decimal('30000')})
        self.assertEqual(set(items["Nasi goreng"].participants.all()),
                         {self.m_user, self.m_ghost})
        self.assertEqual(set(items["Sate ayam"].participants.all()),
                         {self.m_user, self.m_friend})

    def test_create_without_tax_and_service_rejected(self):
        """tax and service are required in itemized mode: omission is a 400,
        while explicit "0.00" saves a clean receipt with no extra charges"""
        payload = {"mode": "ITEMIZED", "items": [
            {"name": "Nasi goreng", "amount": "84000.00",
             "participants": [{"member": self.m_user.id, "weight": "2"},
                              {"member": self.m_ghost.id}]}]}
        missing = self.post_itemized(amount="84000.00", split=payload)
        self.assertEqual(missing.status_code, 400)
        self.assert_nothing_created()

        response = self.post_itemized(amount="84000.00",
                                      split={**payload, "tax": "0.00", "service": "0.00"})
        self.assertEqual(response.status_code, 201)
        expense = GroupExpense.objects.get()
        self.assertEqual(expense.tax, Decimal('0.00'))
        self.assertEqual(expense.service, Decimal('0.00'))

    def test_rounding_reaches_the_endpoint(self):
        """a receipt that doesn't divide evenly: 10.000 across three members,
        the leftover cent to the lowest id; shares still sum to the amount"""
        response = self.post_itemized(amount="10000", split={"mode": "ITEMIZED", "items": [
            {"name": "Kerupuk", "amount": "10000",
             "participants": [{"member": self.m_user.id},
                              {"member": self.m_friend.id},
                              {"member": self.m_ghost.id}]}],
            "tax": "0.00", "service": "0.00"})
        self.assertEqual(response.status_code, 201)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('3333.34'),
            self.m_friend.id: Decimal('3333.33'),
            self.m_ghost.id: Decimal('3333.33')})

    # read

    def test_items_read_back_on_expense(self):
        """the create response and GET both carry the stored receipt in
        entry order: names, amounts and participant member ids, no weights"""
        response = self.post_itemized()
        expense = GroupExpense.objects.get()
        detail = self.client.get(self.detail_url(expense))
        for payload in (response.data, detail.data):
            self.assertEqual(
                [{**i, 'participants': sorted(i['participants'])} for i in payload['items']],
                [
                    {"name": "Nasi goreng", "amount": "60000.00",
                     "participants": sorted([self.m_user.id, self.m_ghost.id])},
                    {"name": "Sate ayam", "amount": "30000.00",
                     "participants": sorted([self.m_user.id, self.m_friend.id])},
                ])

    def test_tax_and_service_read_back(self):
        """the stored breakdown is part of the read response, not only the write"""
        self.post_itemized()
        expense = GroupExpense.objects.get()
        payload = self.client.get(self.detail_url(expense)).data
        self.assertEqual(payload['tax'], '9900.00')
        self.assertEqual(payload['service'], '4500.00')

    def test_tax_and_service_zero_on_non_itemized_write(self):
        """top-level tax/service are read-only; equal and exact rows read 0.00"""
        self.post()
        expense = GroupExpense.objects.get()
        self.assertEqual(expense.tax, Decimal('0.00'))
        self.assertEqual(expense.service, Decimal('0.00'))

    def test_items_empty_for_equal_expense(self):
        """a non-itemized expense reads with an empty items list"""
        self.post()
        expense = GroupExpense.objects.get()
        self.assertEqual(
            self.client.get(self.detail_url(expense)).data['items'], [])

    def test_items_in_list_response(self):
        """the list carries each expense's receipt, matching the detail response"""
        self.post_itemized()
        expense = GroupExpense.objects.get()
        detail = self.client.get(self.detail_url(expense))
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'][0]['items'], detail.data['items'])

    def test_items_in_request_body_ignored(self):
        """items is read-only: a top-level items list changes nothing,
        the only way to write items is through split"""
        response = self.post_itemized(items=[{"name": "Fake", "amount": "1.00",
                                              "participants": [{"member": self.m_user.id}]}])
        self.assertEqual(response.status_code, 201)
        self.assertEqual({i.name for i in GroupExpenseItem.objects.all()},
                         {"Nasi goreng", "Sate ayam"})

    def test_list_query_count_independent_of_expense_count(self):
        """the list prefetches items and participants, so the query count
        doesn't grow with the number of expenses (no N+1)"""
        self.post_itemized()
        with CaptureQueriesContext(connection) as one_expense:
            self.client.get(self.url)
        self.post_itemized()
        self.post_itemized()
        with CaptureQueriesContext(connection) as three_expenses:
            self.client.get(self.url)
        self.assertEqual(len(one_expense), len(three_expenses))

    # validation

    def test_receipt_total_mismatch_rejected(self):
        """amount off by a rupiah from items + tax + service: 400, nothing created"""
        response = self.post_itemized(amount="104399.99")
        self.assertEqual(response.status_code, 400)
        self.assert_nothing_created()
        self.assertEqual(GroupExpenseItem.objects.count(), 0)

    def test_item_without_participants_rejected(self):
        response = self.post_itemized(split={"mode": "ITEMIZED", "items": [
            {"name": "Nasi goreng", "amount": "104400.00", "participants": []}],
            "tax": "0.00", "service": "0.00"})
        self.assertEqual(response.status_code, 400)
        self.assert_nothing_created()

    def test_negative_weight_rejected(self):
        """a negative weight is a 400 at the serializer, not a 500 in services"""
        response = self.post_itemized(split={"mode": "ITEMIZED", "items": [
            {"name": "Nasi goreng", "amount": "104400.00",
             "participants": [{"member": self.m_user.id, "weight": "-1"}]}],
            "tax": "0.00", "service": "0.00"})
        self.assertEqual(response.status_code, 400)
        self.assert_nothing_created()

    def test_mode_field_pairing_enforced(self):
        """itemized rejects shares and participants, requires items plus
        tax and service; equal also rejects tax and service"""
        for split in [
                {"mode": "ITEMIZED", "participants": [self.m_user.id]},
                {"mode": "ITEMIZED", "shares": [
                    {"member": self.m_user.id, "amount": "104400.00"}]},
                {"mode": "ITEMIZED"},
                {"mode": "ITEMIZED", "items": [
                    {"name": "Nasi goreng", "amount": "104400.00",
                     "participants": [{"member": self.m_user.id}]}]},
                {"mode": "EQUAL", "participants": [self.m_user.id], "tax": "1.00"}]:
            with self.subTest(split=split):
                response = self.post_itemized(split=split)
                self.assertEqual(response.status_code, 400)
                self.assert_nothing_created()

    def test_duplicate_member_in_item_participants_rejected(self):
        response = self.post_itemized(split={"mode": "ITEMIZED", "items": [
            {"name": "Nasi goreng", "amount": "104400.00",
             "participants": [{"member": self.m_user.id}, {"member": self.m_user.id}]}],
            "tax": "0.00", "service": "0.00"})
        self.assertEqual(response.status_code, 400)
        self.assert_nothing_created()

    def test_item_field_validation(self):
        """bad item amounts, names, weights and tax: the generic field machinery,
        same shape as the exact class's share-amount tests"""
        good_item = {"name": "Nasi goreng", "amount": "104400.00",
                     "participants": [{"member": self.m_user.id}]}
        cases = [
            ("item amount zero", [{"name": "Nasi goreng", "amount": "0",
                                   "participants": [{"member": self.m_user.id}]}], {}),
            ("item amount negative", [dict(good_item, amount="-5.00")], {}),
            ("item amount three decimals", [dict(good_item, amount="104400.001")], {}),
            ("item name missing", [{"amount": "104400.00",
                                    "participants": [{"member": self.m_user.id}]}], {}),
            ("item name blank", [dict(good_item, name="")], {}),
            ("item name too long", [dict(good_item, name="nasi" * 40)], {}),
            ("weight zero", [{"name": "Nasi goreng", "amount": "104400.00",
                              "participants": [{"member": self.m_user.id, "weight": "0"}]}], {}),
            ("tax negative", [good_item], {"tax": "-1.00"}),
        ]
        for label, items, split_extra in cases:
            with self.subTest(case=label):
                response = self.post_itemized(
                    split={"mode": "ITEMIZED", "items": items,
                           "tax": "0.00", "service": "0.00", **split_extra})
                self.assertEqual(response.status_code, 400)
                self.assert_nothing_created()

    # edit

    def test_edit_regenerates_items_and_shares(self):
        """a new itemized split replaces the rows from scratch: no orphans"""
        expense = self.make_itemized_expense()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "ITEMIZED", "items": [
                {"name": "Es kopi", "amount": "104400.00", "participants": [
                    {"member": self.m_user.id}, {"member": self.m_friend.id},
                    {"member": self.m_ghost.id}]}],
                "tax": "0.00", "service": "0.00"}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([i['name'] for i in response.data['items']], ["Es kopi"])
        items = GroupExpenseItem.objects.all()
        self.assertEqual([i.name for i in items], ["Es kopi"])
        self.assertEqual(set(items[0].participants.all()),
                         {self.m_user, self.m_friend, self.m_ghost})
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('34800'),
            self.m_friend.id: Decimal('34800'),
            self.m_ghost.id: Decimal('34800')})

    def test_switch_itemized_to_equal_drops_items(self):
        """switching modes away from ITEMIZED drops the receipt:
        items regenerate exactly like shares do"""
        expense = self.make_itemized_expense()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "EQUAL", "participants": [
                self.m_user.id, self.m_friend.id, self.m_ghost.id]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['split_mode'], "EQUAL")
        self.assertEqual(response.data['items'], [])
        self.assertEqual(GroupExpenseItem.objects.count(), 0)
        expense.refresh_from_db()
        self.assertEqual(expense.tax, Decimal('0.00'))
        self.assertEqual(expense.service, Decimal('0.00'))
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('34800'),
            self.m_friend.id: Decimal('34800'),
            self.m_ghost.id: Decimal('34800')})

    def test_edit_itemized_without_tax_and_service_rejected(self):
        """a new itemized split must resend the breakdown, like the create path"""
        expense = self.make_itemized_expense()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "ITEMIZED", "items": [
                {"name": "Es kopi", "amount": "104400.00", "participants": [
                    {"member": self.m_user.id}]}]}}, format='json')
        self.assertEqual(response.status_code, 400)
        expense.refresh_from_db()
        self.assertEqual(expense.tax, Decimal('9900.00'))
        self.assertEqual(expense.service, Decimal('4500.00'))

    def test_switch_equal_to_itemized(self):
        self.post()  # the base payload: 90.00 EUR split equally three ways
        expense = GroupExpense.objects.get()
        response = self.client.patch(self.detail_url(expense), {
            "split": {"mode": "ITEMIZED", "items": [
                {"name": "Everything", "amount": "90.00", "participants": [
                    {"member": self.m_user.id}, {"member": self.m_friend.id}]}],
                "tax": "0.00", "service": "0.00"}},
            format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['split_mode'], "ITEMIZED")
        self.assertEqual(GroupExpenseItem.objects.count(), 1)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('45.00'),
            self.m_friend.id: Decimal('45.00')})

    def test_amount_only_patch_rejected(self):
        """amount can't change without its split on an itemized expense"""
        expense = self.make_itemized_expense()
        response = self.client.patch(self.detail_url(expense),
                                     {"amount": "110000.00"}, format='json')
        self.assertEqual(response.status_code, 400)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('104400.00'))
        self.assertEqual(GroupExpenseItem.objects.count(), 2)  # rows untouched

    def test_edit_with_new_itemized_split_and_amount(self):
        """the allowed branch of the amount rule: amount and split change together"""
        expense = self.make_itemized_expense()
        response = self.client.patch(self.detail_url(expense), {
            "amount": "145200.00",
            "split": {"mode": "ITEMIZED", "items": [
                {"name": "Nasi goreng", "amount": "87000.00",
                 "participants": [{"member": self.m_user.id, "weight": "2"},
                                  {"member": self.m_ghost.id}]},
                {"name": "Ikan bakar", "amount": "58200.00",
                 "participants": [{"member": self.m_friend.id}]}],
                "tax": "0.00", "service": "0.00"}}, format='json')
        self.assertEqual(response.status_code, 200)
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('145200.00'))
        self.assertEqual([i.name for i in GroupExpenseItem.objects.all()],
                         ["Nasi goreng", "Ikan bakar"])
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {
            self.m_user.id: Decimal('58000'),
            self.m_ghost.id: Decimal('29000'),
            self.m_friend.id: Decimal('58200')})

    def test_noop_patch_preserves_the_receipt(self):
        """a PATCH without amount or split keeps the rows: items are only
        deleted when a split is present"""
        expense = self.make_itemized_expense()
        response = self.client.patch(self.detail_url(expense),
                                     {"description": "Lunch"}, format='json')
        self.assertEqual(response.status_code, 200)
        expense.refresh_from_db()
        self.assertEqual(expense.description, "Lunch")
        self.assertEqual(expense.tax, Decimal('9900.00'))
        self.assertEqual(expense.service, Decimal('4500.00'))
        self.assertEqual(GroupExpenseItem.objects.count(), 2)
        self.assertEqual(GroupExpenseShare.objects.count(), 3)

    # delete

    def test_delete_itemized_expense_is_soft(self):
        """DELETE -> 204: the row, its shares and its receipt survive"""
        expense = self.make_itemized_expense()
        response = self.client.delete(self.detail_url(expense))
        self.assertEqual(response.status_code, 204)
        expense.refresh_from_db()
        self.assertIsNotNone(expense.deleted_at)
        self.assertEqual(GroupExpenseItem.objects.count(), 2)
        self.assertEqual(GroupExpenseShare.objects.count(), 3)

    # integration

    def test_balances_with_itemized_split(self):
        """balances work the same for every mode: they come out of the shares either way;
        an IDR expense in the EUR group keeps its own currency bucket"""
        self.post_itemized()
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'IDR': Decimal('34800')},   # paid 104400, owes 69600
            self.m_friend.id: {'IDR': Decimal('-11600')},
            self.m_ghost.id: {'IDR': Decimal('-23200')}})


class SettlementTest(GroupExpenseViewTestBase):
    """record payments between members, balances include them"""

    def setUp(self):
        super().setUp()
        self.url = reverse('split:settlement-listcreate', kwargs={'group_id': self.group.id})

    def payload(self, **overrides):
        data = {
            "amount": "30.00",
            "date": "2026-11-04",
            "from_member": self.m_friend.id,
            "to_member": self.m_user.id,
        }
        data.update(overrides)
        return data

    def make_settlement(self, from_member, to_member, amount, currency=None, when=None):
        """settlement row straight into the ORM, the way the create view builds them"""
        return Settlement.objects.create(
            group=self.group, from_member=from_member, to_member=to_member,
            amount=Decimal(amount), currency=currency or self.group.currency,
            date=when or date(2026, 11, 4), logged_by=self.user)

    # create

    def test_create_settlement(self):
        """201, row saved with logged_by from the requester, note optional"""
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        settlement = Settlement.objects.get()
        self.assertEqual(settlement.group, self.group)
        self.assertEqual(settlement.from_member, self.m_friend)
        self.assertEqual(settlement.to_member, self.m_user)
        self.assertEqual(settlement.amount, Decimal('30.00'))
        self.assertEqual(settlement.currency, "EUR")
        self.assertEqual(settlement.logged_by, self.user)
        # note is optional, and saved when given
        response = self.client.post(self.url, self.payload(amount="10.00", note="Sent via BCA"), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Settlement.objects.get(amount=Decimal('10.00')).note, "Sent via BCA")

    def test_create_response_shape(self):
        """exact key set, group and logged_by filled by the view, not the body"""
        response = self.client.post(self.url, self.payload(note="dinner payback"), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(set(response.data.keys()), {
            'id', 'group', 'from_member', 'to_member', 'amount',
            'currency', 'date', 'note', 'logged_by', 'created_at'})
        self.assertEqual(response.data['group'], self.group.id)
        self.assertEqual(response.data['from_member'], self.m_friend.id)
        self.assertEqual(response.data['to_member'], self.m_user.id)
        self.assertEqual(response.data['amount'], '30.00')
        self.assertEqual(response.data['currency'], 'EUR')
        self.assertEqual(response.data['date'], '2026-11-04')
        self.assertEqual(response.data['note'], 'dinner payback')
        self.assertEqual(response.data['logged_by'], self.user.id)

    def test_currency_defaults_to_group_currency(self):
        """no currency in the body: the group's is used; an explicit one is respected"""
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Settlement.objects.get().currency, "EUR")
        response = self.client.post(self.url, self.payload(currency="USD"), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Settlement.objects.filter(currency="USD").count(), 1)

    def test_invalid_currency_rejected(self):
        """unknown currency code rejected; explicit null is too, only omission falls back"""
        response = self.client.post(self.url, self.payload(currency="XXX"), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('currency', response.data)
        # required=False but not allow_null: null is a 400, unlike omitting the key
        response = self.client.post(self.url, self.payload(currency=None), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('currency', response.data)
        self.assertEqual(Settlement.objects.count(), 0)

    def test_members_must_belong_to_group(self):
        """from_member/to_member from another group, or who left: 400"""
        # from_member is an outsider returns 400
        response = self.client.post(self.url, self.payload(from_member=self.m_other.id), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('from_member', response.data)

        # to_member is an outsider returns 400
        response = self.client.post(self.url, self.payload(to_member=self.m_other.id), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('to_member', response.data)

        # from_member is a member who left returns 400
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('from_member', response.data)
        self.assertEqual(Settlement.objects.count(), 0)

    def test_nonexistent_member_rejected(self):
        """a member id that doesn't exist at all: 400 via GroupMemberField"""
        response = self.client.post(self.url, self.payload(from_member=999999), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('from_member', response.data)
        response = self.client.post(self.url, self.payload(to_member=999999), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('to_member', response.data)
        self.assertEqual(Settlement.objects.count(), 0)

    def test_paying_yourself_rejected(self):
        """from_member == to_member: a clean 400, not the DB constraint's 500"""
        response = self.client.post(self.url, self.payload(to_member=self.m_friend.id), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('non_field_errors', response.data)
        self.assertEqual(Settlement.objects.count(), 0)

    def test_amount_validation(self):
        """zero, negative and below-one-cent amounts rejected, like expenses"""
        for amount in ["0", "-10.00", "0.001"]:
            with self.subTest(amount=amount):
                response = self.client.post(self.url, self.payload(amount=amount), format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn('amount', response.data)
        self.assertEqual(Settlement.objects.count(), 0)

    def test_required_fields(self):
        """missing from_member/to_member/amount/date each rejected with the field named"""
        for field in ["from_member", "to_member", "amount", "date"]:
            with self.subTest(field=field):
                data = self.payload()
                del data[field]
                response = self.client.post(self.url, data, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)
        self.assertEqual(Settlement.objects.count(), 0)

    # list & access

    def test_list_only_this_groups_settlements(self):
        """newest date first, same-date ties by newest created; other groups invisible"""
        self.make_settlement(self.m_friend, self.m_user, '10.00', when=date(2026, 11, 1))
        self.make_settlement(self.m_friend, self.m_user, '20.00', when=date(2026, 11, 1))
        self.make_settlement(self.m_friend, self.m_user, '30.00', when=date(2026, 11, 4))
        m_other2 = GroupMember.objects.create(group=self.other_group, display_name="Stranger")
        Settlement.objects.create(
            group=self.other_group, from_member=self.m_other, to_member=m_other2,
            amount=Decimal('50.00'), currency="IDR", date=date(2026, 11, 4), logged_by=self.outsider)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s['amount'] for s in response.data['results']], ['30.00', '20.00', '10.00'])

    def test_access_mirrors_expenses(self):
        """outsider 404, member who left 404, unauthenticated 401, unverified 403"""
        # non-member cannot read and create settlement in the group, returns 404
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 404)

        # member who left cannot read and create settlement in the group, returns 404
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 404)

        # unauthenticated user cannot read and create settlement in the group, returns 401
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 401)

        # user with unverified email cannot read and create settlement in the group, returns 403
        self.friend.is_verified = False
        self.friend.save()
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        client.force_authenticate(user=self.friend)
        self.assertEqual(client.get(self.url).status_code, 403)
        self.assertEqual(client.post(self.url, self.payload(), format='json').status_code, 403)
        self.assertEqual(Settlement.objects.count(), 0)

    # balances integration

    def test_balances_include_settlements(self):
        """90 split three ways, m_friend settles 30 with m_user: balances shift by it"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('30.00')},
            self.m_friend.id: {'EUR': Decimal('0.00')},
            self.m_ghost.id: {'EUR': Decimal('-30.00')}})
        
        # a settlement in another currency only moves that currency
        self.add_expense(self.m_friend, [self.m_friend, self.m_ghost], '60000.00', currency='IDR')
        response = self.client.post(self.url, self.payload(
            amount="10000.00", currency="IDR",
            from_member=self.m_ghost.id, to_member=self.m_friend.id), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('30.00')},
            self.m_friend.id: {'EUR': Decimal('0.00'), 'IDR': Decimal('20000.00')},
            self.m_ghost.id: {'EUR': Decimal('-30.00'), 'IDR': Decimal('-20000.00')}})

    def test_two_person_settle_to_zero(self):
        """A +50 / B -50, B pays A 50 -> both keep their EUR key at exactly 0.00"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '100.00')
        response = self.client.post(self.url, self.payload(amount="50.00"), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('0.00')},
            self.m_friend.id: {'EUR': Decimal('0.00')},
            self.m_ghost.id: {}})

    def test_soft_deleted_settlement_excluded(self):
        """settlement with deleted_at set: as if it never happened"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '100.00')
        settlement = self.make_settlement(self.m_friend, self.m_user, '20.00')
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('30.00')},
            self.m_friend.id: {'EUR': Decimal('-30.00')},
            self.m_ghost.id: {}})
        settlement.deleted_at = timezone.now()
        settlement.save()
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('50.00')},
            self.m_friend.id: {'EUR': Decimal('-50.00')},
            self.m_ghost.id: {}})
        # and it's gone from the list too
        response = self.client.get(self.url)
        self.assertEqual(response.data['results'], [])

    def test_who_owes_whom_after_full_settlement(self):
        """once everything is settled, who_owes_whom returns no transfers"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.make_settlement(self.m_friend, self.m_user, '30.00')
        self.make_settlement(self.m_ghost, self.m_user, '30.00')
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('0.00')},
            self.m_friend.id: {'EUR': Decimal('0.00')},
            self.m_ghost.id: {'EUR': Decimal('0.00')}})
        self.assertEqual(who_owes_whom(group_balances(self.group)), [])

    def test_settlement_only_currency_appears(self):
        """a currency settled in but never expensed still shows up, and only there"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.post(self.url, self.payload(amount="25.00", currency="USD"), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('60.00'), 'USD': Decimal('-25.00')},
            self.m_friend.id: {'EUR': Decimal('-30.00'), 'USD': Decimal('25.00')},
            self.m_ghost.id: {'EUR': Decimal('-30.00')}})

    def test_left_member_settlements_still_count(self):
        """contract says any status: leaving doesn't erase a member's settlement history"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '100.00')
        self.make_settlement(self.m_friend, self.m_user, '20.00')
        before = group_balances(self.group)
        self.assertEqual(before[self.m_friend.id], {'EUR': Decimal('-30.00')})
        self.m_friend.status = GroupMember.Status.LEFT
        self.m_friend.save()
        after = group_balances(self.group)
        self.assertIn(self.m_friend.id, after)
        self.assertEqual(after, before)

    def test_ghost_can_send_and_receive(self):
        """a ghost can be on either side of a settlement"""
        response = self.client.post(self.url,
                                    self.payload(from_member=self.m_ghost.id, amount="5.00"), format='json')
        self.assertEqual(response.status_code, 201)
        response = self.client.post(self.url, self.payload(
            from_member=self.m_user.id, to_member=self.m_ghost.id, amount="3.00"), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(group_balances(self.group), {
            self.m_user.id: {'EUR': Decimal('-2.00')},
            self.m_friend.id: {},
            self.m_ghost.id: {'EUR': Decimal('2.00')}})


class BalancesEndpointTest(GroupExpenseViewTestBase):
    """GET groups/<gid>/balances/: group_balances() through the API"""

    def setUp(self):
        super().setUp()
        self.url = reverse('split:group-balances', kwargs={'group_id': self.group.id})

    def row(self, response, member):
        return next(r for r in response.data if r['member'] == member.id)

    def test_no_expenses_lists_every_member_with_empty_balances(self):
        """all members appear, sorted by id; LEFT and ghost members included"""
        m_left = GroupMember.objects.create(group=self.group, display_name="Gone")
        m_left.status = GroupMember.Status.LEFT
        m_left.left_at = timezone.now()
        m_left.save(update_fields=['status', 'left_at'])
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r['member'] for r in response.data],
                         sorted([self.m_user.id, self.m_friend.id, self.m_ghost.id, m_left.id]))
        for row in response.data:
            self.assertEqual(row['balances'], [])

    def test_left_member_with_history_keeps_their_row(self):
        """any status means LEFT too: a member who settles out and then
        leaves keeps their row, with the kept 0.00 key. Reached through
        the real leave endpoint, so the guard only passes on a zero balance."""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '100.00')
        Settlement.objects.create(
            group=self.group, from_member=self.m_friend, to_member=self.m_user,
            amount=Decimal('50.00'), currency="EUR",
            date=date(2026, 11, 4), logged_by=self.user)
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.client.post(
            reverse('split:group-leave', kwargs={'group_id': self.group.id})).status_code, 204)
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.url)
        self.assertEqual(self.row(response, self.m_friend)['balances'],
                         [{'currency': 'EUR', 'amount': '0.00'}])

    def test_shape_and_values(self):
        """payer +amount, participants -share each; names follow the one name rule"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # payer participates too: +90 paid - 30 own share = +60
        self.assertEqual(self.row(response, self.m_user), {
            'member': self.m_user.id, 'name': 'Dewi User',
            'balances': [{'currency': 'EUR', 'amount': '60.00'}]})
        self.assertEqual(self.row(response, self.m_friend)['balances'],
                         [{'currency': 'EUR', 'amount': '-30.00'}])
        # ghost: display_name wins
        self.assertEqual(self.row(response, self.m_ghost)['name'], 'Mom')
        self.assertEqual(self.row(response, self.m_ghost)['balances'],
                         [{'currency': 'EUR', 'amount': '-30.00'}])

    def test_currencies_sorted_and_never_combined(self):
        """several currencies on one member: entries sorted by code, separate amounts"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        self.add_expense(self.m_friend, [self.m_user, self.m_friend], '50.00', currency='USD')
        response = self.client.get(self.url)
        self.assertEqual(self.row(response, self.m_user)['balances'], [
            {'currency': 'EUR', 'amount': '45.00'},
            {'currency': 'USD', 'amount': '-25.00'}])
        self.assertEqual(self.row(response, self.m_friend)['balances'], [
            {'currency': 'EUR', 'amount': '-45.00'},
            {'currency': 'USD', 'amount': '25.00'}])

    def test_soft_deleted_expense_excluded(self):
        """a soft-deleted expense counts as if it never existed"""
        expense = self.add_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        expense.deleted_at = timezone.now()
        expense.save(update_fields=['deleted_at'])
        response = self.client.get(self.url)
        for row in response.data:
            self.assertEqual(row['balances'], [])

    def test_settlements_included(self):
        """a recorded payment shifts the nets exactly like group_balances does"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        Settlement.objects.create(
            group=self.group, from_member=self.m_friend, to_member=self.m_user,
            amount=Decimal('30.00'), currency="EUR",
            date=date(2026, 11, 4), logged_by=self.user)
        response = self.client.get(self.url)
        # +60 net, minus the 30 just received = +30; the friend is settled out
        self.assertEqual(self.row(response, self.m_user)['balances'],
                         [{'currency': 'EUR', 'amount': '30.00'}])
        self.assertEqual(self.row(response, self.m_friend)['balances'],
                         [{'currency': 'EUR', 'amount': '0.00'}])
        self.assertEqual(self.row(response, self.m_ghost)['balances'],
                         [{'currency': 'EUR', 'amount': '-30.00'}])

    def test_settlement_only_currency_in_json(self):
        """a currency that exists only through a settlement still appears,
        as its own sorted entry; mirrors the service-level USD test"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        Settlement.objects.create(
            group=self.group, from_member=self.m_friend, to_member=self.m_user,
            amount=Decimal('25.00'), currency="USD",
            date=date(2026, 11, 4), logged_by=self.user)
        response = self.client.get(self.url)
        self.assertEqual(self.row(response, self.m_user)['balances'], [
            {'currency': 'EUR', 'amount': '60.00'},
            {'currency': 'USD', 'amount': '-25.00'}])
        self.assertEqual(self.row(response, self.m_friend)['balances'], [
            {'currency': 'EUR', 'amount': '-30.00'},
            {'currency': 'USD', 'amount': '25.00'}])
        self.assertEqual(self.row(response, self.m_ghost)['balances'],
                         [{'currency': 'EUR', 'amount': '-30.00'}])

    # access: same shared rule as every GroupURLView endpoint

    def test_post_rejected(self):
        """read-only endpoint: POST is a 405"""
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, 405)

    def test_non_member_gets_404(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_nonexistent_group_gets_404(self):
        url = reverse('split:group-balances', kwargs={'group_id': 999999})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_unauthenticated_rejected(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_unverified_email_rejected(self):
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        self.user.is_verified = False
        self.user.save()
        client.force_authenticate(user=self.user)
        self.assertEqual(client.get(self.url).status_code, 403)


class SettleUpEndpointTest(GroupExpenseViewTestBase):
    """GET groups/<gid>/settle-up/: who_owes_whom() through the API"""

    def setUp(self):
        super().setUp()
        self.url = reverse('split:group-settle-up', kwargs={'group_id': self.group.id})

    def test_settled_group_returns_empty_list(self):
        """no expenses, no settlements: nothing to settle"""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [])

    def test_suggestions_after_one_expense(self):
        """90 split three ways: both non-payers owe the payer 30; exact shape"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # debtors tie at 30.00 each, so member id order decides
        self.assertEqual(response.data, [
            {'from_member': self.m_friend.id, 'to_member': self.m_user.id,
             'currency': 'EUR', 'amount': '30.00'},
            {'from_member': self.m_ghost.id, 'to_member': self.m_user.id,
             'currency': 'EUR', 'amount': '30.00'}])

    def test_settlement_removes_its_suggestion(self):
        """recording the suggested payment removes exactly that transfer"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        Settlement.objects.create(
            group=self.group, from_member=self.m_friend, to_member=self.m_user,
            amount=Decimal('30.00'), currency="EUR",
            date=date(2026, 11, 4), logged_by=self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.data, [
            {'from_member': self.m_ghost.id, 'to_member': self.m_user.id,
             'currency': 'EUR', 'amount': '30.00'}])

    def test_overpaid_settlement_flips_direction(self):
        """paying back more than owed reverses the roles: yesterday's debtor
        is owed, and the suggestion points the other way"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '100.00')
        Settlement.objects.create(
            group=self.group, from_member=self.m_friend, to_member=self.m_user,
            amount=Decimal('60.00'), currency="EUR",
            date=date(2026, 11, 4), logged_by=self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.data, [
            {'from_member': self.m_user.id, 'to_member': self.m_friend.id,
             'currency': 'EUR', 'amount': '10.00'}])

    def test_multi_currency_transfers_sorted(self):
        """transfers of several currencies: currency blocks ordered, 
        amounts never combined, directions independent per currency"""
        self.add_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        self.add_expense(self.m_friend, [self.m_user, self.m_friend], '20.00', currency='IDR')
        response = self.client.get(self.url)
        self.assertEqual(response.data, [
            {'from_member': self.m_friend.id, 'to_member': self.m_user.id,
             'currency': 'EUR', 'amount': '45.00'},
            {'from_member': self.m_user.id, 'to_member': self.m_friend.id,
             'currency': 'IDR', 'amount': '10.00'}])

    def test_deleted_expense_excluded(self):
        """a deleted expense's debts vanish from the suggestions; deleted
        through the real DELETE endpoint. Settlements have no delete path,
        so their deleted_at half lives in the service-level tests only."""
        expense = self.add_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost], '90.00')
        self.client.delete(reverse('split:expense-retrieveupdatedelete',
                                   kwargs={'group_id': self.group.id, 'id': expense.id}))
        response = self.client.get(self.url)
        self.assertEqual(response.data, [])

    # access: same shared rule as every GroupURLView endpoint

    def test_post_rejected(self):
        """read-only endpoint: POST is a 405"""
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, 405)

    def test_non_member_gets_404(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_nonexistent_group_gets_404(self):
        url = reverse('split:group-settle-up', kwargs={'group_id': 999999})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_unauthenticated_rejected(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_unverified_email_rejected(self):
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        self.user.is_verified = False
        self.user.save()
        client.force_authenticate(user=self.user)
        self.assertEqual(client.get(self.url).status_code, 403)


class GhostMemberCreateTest(GroupExpenseViewTestBase):
    """create a ghost member (user null) through the API"""

    def setUp(self):
        super().setUp()
        self.url = reverse('split:ghost-member-create', kwargs={'group_id': self.group.id})

    def payload(self, **overrides):
        data = {"display_name": "Dad"}
        data.update(overrides)
        return data

    def test_create_ghost_member(self):
        """201; row saved with user null and status ACTIVE; response is the
        read serializer's shape, so it matches members in the group payload"""
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        member = GroupMember.objects.get(display_name="Dad")
        self.assertEqual(member.group, self.group)
        self.assertIsNone(member.user)
        self.assertEqual(member.status, GroupMember.Status.ACTIVE)
        self.assertEqual(set(response.data.keys()),
                         {'id', 'user', 'name', 'display_name', 'is_ghost',
                          'status', 'joined_at', 'left_at'})
        self.assertEqual(response.data['id'], member.id)
        self.assertIsNone(response.data['user'])
        self.assertTrue(response.data['is_ghost'])
        self.assertEqual(response.data['name'], "Dad")

    def test_created_ghost_is_immediately_usable_in_the_ledger(self):
        """the step 9 end-to-end: ghost created via API, then payer and
        participant on an expense in the same shape the UI would do it"""
        ghost_id = self.client.post(self.url, self.payload(), format='json').data['id']
        expense_url = reverse('split:expense-listcreate',
                              kwargs={'group_id': self.group.id})
        response = self.client.post(expense_url,
            {"amount": "90.00", "date": "2026-11-14", "description": "Dinner",
             "payer": ghost_id,
             "split": {"mode": "EQUAL", "participants": [self.m_user.id, ghost_id]}},
            format='json')
        self.assertEqual(response.status_code, 201)
        shares = {s.member_id: s.share for s in GroupExpenseShare.objects.all()}
        self.assertEqual(shares, {self.m_user.id: Decimal('45.00'),
                                  ghost_id: Decimal('45.00')})

    def test_blank_display_name_rejected(self):
        """blank after trimming is a 400, no row created"""
        self.assertEqual(self.client.post(
            self.url, self.payload(display_name=""), format='json').status_code, 400)
        self.assertEqual(self.client.post(
            self.url, self.payload(display_name="   "), format='json').status_code, 400)
        self.assertEqual(self.group.members.count(), 3)

    def test_duplicate_ghost_name_in_group_rejected(self):
        """m_ghost is already "Mom": clean 400, not an IntegrityError 500"""
        response = self.client.post(self.url, self.payload(display_name="Mom"), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('display_name', response.data)
        self.assertEqual(self.group.members.count(), 3)

    def test_same_name_in_other_group_allowed(self):
        """uniqueness is per group, like the DB constraint"""
        self.client.force_authenticate(user=self.outsider)
        other_url = reverse('split:ghost-member-create',
                            kwargs={'group_id': self.other_group.id})
        response = self.client.post(other_url, {"display_name": "Mom"}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertTrue(GroupMember.objects.filter(
            group=self.other_group, display_name="Mom").exists())

    def test_extra_fields_are_ignored(self):
        """display_name is the only writable field: user, status, left_at and
        group in the body change nothing"""
        response = self.client.post(self.url, self.payload(
            user=self.friend.id, status="LEFT", left_at="2026-11-01T00:00:00Z",
            group=self.other_group.id), format='json')
        self.assertEqual(response.status_code, 201)
        member = GroupMember.objects.get(display_name="Dad")
        self.assertIsNone(member.user)
        self.assertEqual(member.status, GroupMember.Status.ACTIVE)
        self.assertIsNone(member.left_at)
        self.assertEqual(member.group, self.group)

    def test_non_member_gets_404(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 404)
        self.assertEqual(self.group.members.count(), 3)

    def test_member_who_left_gets_404(self):
        self.m_user.status = GroupMember.Status.LEFT
        self.m_user.save()
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 404)
        self.assertEqual(self.group.members.count(), 3)

    def test_unauthenticated_rejected(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 401)

    def test_unverified_email_rejected(self):
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        self.friend.is_verified = False
        self.friend.save()
        client.force_authenticate(user=self.friend)
        self.assertEqual(
            client.post(self.url, self.payload(), format='json').status_code, 403)
        self.assertEqual(self.group.members.count(), 3)


class GhostWriteAccessTest(APITestCase):
    """
    every write endpoint requires a logged-in User who is an active *real* GroupMember. get_group matches on members__user, and a ghost row has user=null, so a group whose members are all ghosts grants nothing on any write endpoint, no matter who asks. This is the anchor that ghost
    view tokens must never bypass.
    """
    client_class = ForceVerifyEmailAPIClient

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        # a group whose only member rows are ghosts — no real member exists
        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)
        cls.m_ghost = GroupMember.objects.create(group=cls.group, display_name="Mom")
        cls.m_ghost2 = GroupMember.objects.create(group=cls.group, display_name="Dad")
        # ledger rows referencing the ghosts, all valid, proving they grant nothing
        cls.expense = GroupExpense.objects.create(
            group=cls.group, payer=cls.m_ghost, logged_by=cls.user,
            amount=Decimal('90.00'), date=date(2026, 10, 20), description="Dinner")
        GroupExpenseShare.objects.create(expense=cls.expense, member=cls.m_ghost,
                                         share=Decimal('90.00'))

        cls.expense_list_url = reverse('split:expense-listcreate',
                                       kwargs={'group_id': cls.group.id})
        cls.expense_detail_url = reverse('split:expense-retrieveupdatedelete',
                                         kwargs={'group_id': cls.group.id, 'id': cls.expense.id})
        cls.settlement_url = reverse('split:settlement-listcreate',
                                     kwargs={'group_id': cls.group.id})
        cls.member_url = reverse('split:ghost-member-create',
                                 kwargs={'group_id': cls.group.id})

    def setUp(self):
        self.client.force_authenticate(user=self.user)

    def test_expense_writes_404(self):
        """create, edit and delete all 404; the stored expense is untouched"""
        create = self.client.post(self.expense_list_url, {
            "amount": "10.00", "date": "2026-11-14", "description": "Nope",
            "payer": self.m_ghost.id,
            "split": {"mode": "EQUAL", "participants": [self.m_ghost.id]}}, format='json')
        self.assertEqual(create.status_code, 404)
        patch = self.client.patch(self.expense_detail_url,
                                  {"description": "Nope"}, format='json')
        self.assertEqual(patch.status_code, 404)
        self.assertEqual(self.client.delete(self.expense_detail_url).status_code, 404)
        self.assertEqual(GroupExpense.objects.count(), 1)
        self.expense.refresh_from_db()
        self.assertEqual(self.expense.description, "Dinner")
        self.assertIsNone(self.expense.deleted_at)

    def test_settlement_and_member_create_404(self):
        """fully valid payloads, so the 404 can only come from the access rule"""
        settlement = self.client.post(self.settlement_url, {
            "amount": "30.00", "date": "2026-11-14",
            "from_member": self.m_ghost.id, "to_member": self.m_ghost2.id}, format='json')
        self.assertEqual(settlement.status_code, 404)
        member = self.client.post(self.member_url, {"display_name": "Sis"}, format='json')
        self.assertEqual(member.status_code, 404)
        self.assertEqual(Settlement.objects.count(), 0)
        self.assertEqual(self.group.members.count(), 2)

    def test_receipt_endpoints_404(self):
        """upload, download, delete, read: receipts are private group
        data and the read is cost-bearing, and none of it is reachable
        when the group has no real member. The model stays mocked so a
        broken gate fails here instead of phoning the real API"""
        url = reverse('split:expense-receipt',
                      kwargs={'group_id': self.group.id, 'id': self.expense.id})
        read_url = reverse('split:expense-receipt-read',
                           kwargs={'group_id': self.group.id, 'id': self.expense.id})
        self.assertEqual(self.client.post(
            url, {'file': SimpleUploadedFile('receipt.jpg', b'x')},
            format='multipart').status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        with patch('split.services.OpenAI'):
            self.assertEqual(self.client.post(read_url).status_code, 404)


class ViewTokenHashTest(SimpleTestCase):
    """pure-function battery for the token hash, in the spirit of
    SplitEqualTest: the properties the read endpoint's lookup relies on"""
    def test_same_token_hashes_the_same(self):
        # deterministic: without this, there is nothing to look a token up by
        self.assertEqual(hash_token("abc123"), hash_token("abc123"))

    def test_hash_is_sha256_hex(self):
        # 64 lowercase hex chars: the shape stored in view_token_hash
        self.assertRegex(hash_token("abc123"), r'^[0-9a-f]{64}$')

    def test_different_tokens_hash_differently(self):
        self.assertNotEqual(hash_token("abc"), hash_token("abd"))

    def test_keyed_by_secret_key(self):
        # a leaked database alone (no SECRET_KEY) maps no token to any member
        with override_settings(SECRET_KEY="one"):
            a = hash_token("abc")
        with override_settings(SECRET_KEY="two"):
            b = hash_token("abc")
        self.assertNotEqual(a, b)


class ViewTokenGenerateTest(GroupExpenseViewTestBase):
    """minting and rotating a ghost's view token"""

    def setUp(self):
        super().setUp()
        self.url = reverse('split:view-token-generate',
                           kwargs={'group_id': self.group.id, 'member_id': self.m_ghost.id})

    def test_generate_returns_token_and_stores_only_the_hash(self):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 201)
        self.assertIn('token', response.data)
        self.assertIn('created_at', response.data)
        self.m_ghost.refresh_from_db()
        # stored value is the hash of the returned raw token, never the raw token
        self.assertEqual(self.m_ghost.view_token_hash, hash_token(response.data['token']))
        self.assertNotEqual(self.m_ghost.view_token_hash, response.data['token'])
        self.assertIsNotNone(self.m_ghost.view_token_created_at)

    def test_rotate_replaces_the_hash(self):
        """a second POST mints a new token and the first one's hash is gone:
        at most one token per ghost ever works"""
        first = self.client.post(self.url).data['token']
        second = self.client.post(self.url).data['token']
        self.assertNotEqual(first, second)
        self.m_ghost.refresh_from_db()
        self.assertEqual(self.m_ghost.view_token_hash, hash_token(second))
        self.assertNotEqual(self.m_ghost.view_token_hash, hash_token(first))

    def test_real_member_target_is_400(self):
        """real members have logins; view links are the ghost access path"""
        url = reverse('split:view-token-generate',
                      kwargs={'group_id': self.group.id, 'member_id': self.m_user.id})
        self.assertEqual(self.client.post(url).status_code, 400)
        self.m_user.refresh_from_db()
        self.assertIsNone(self.m_user.view_token_hash)
        self.assertIsNone(self.m_user.view_token_created_at)

    def test_ghost_who_left_is_400(self):
        self.m_ghost.status = GroupMember.Status.LEFT
        self.m_ghost.save()
        self.assertEqual(self.client.post(self.url).status_code, 400)
        self.m_ghost.refresh_from_db()
        self.assertIsNone(self.m_ghost.view_token_hash)

    def test_member_of_another_group_is_404(self):
        """the lookup is scoped to the URL's group, so a foreign member id
        is just not found, never minted for"""
        url = reverse('split:view-token-generate',
                      kwargs={'group_id': self.group.id, 'member_id': self.m_other.id})
        self.assertEqual(self.client.post(url).status_code, 404)
        self.m_other.refresh_from_db()
        self.assertIsNone(self.m_other.view_token_hash)

    def test_non_member_caller_is_404(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.m_ghost.refresh_from_db()
        self.assertIsNone(self.m_ghost.view_token_hash)

    def test_member_who_left_gets_404(self):
        self.m_user.status = GroupMember.Status.LEFT
        self.m_user.save()
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.m_ghost.refresh_from_db()
        self.assertIsNone(self.m_ghost.view_token_hash)

    def test_unauthenticated_rejected(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post(self.url).status_code, 401)

    def test_unverified_email_rejected(self):
        client = APIClient()  # plain client: ForceVerifyEmailAPIClient would verify the user
        self.friend.is_verified = False
        self.friend.save()
        client.force_authenticate(user=self.friend)
        self.assertEqual(client.post(self.url).status_code, 403)

    def test_get_not_allowed(self):
        """this endpoint only mints; reading *with* a token is phase 2's
        separate view, and this 405 keeps the two from converging"""
        self.assertEqual(self.client.get(self.url).status_code, 405)


class GhostGroupViewTest(GroupExpenseViewTestBase):
    """
    The ghost's read-only snapshot.

    Every request in this class is unauthenticated because the token is
    the whole credential, so setUp undoes the base class's
    force_authenticate. 
    On top of the base fixture, this class adds one ledger state:
    90 EUR paid by m_user, split 45/45 with the ghost, then the ghost
    paid m_user 10 back -> m_user +35 EUR, ghost -35 EUR, exactly one
    transfer: ghost -> m_user 35.00 EUR.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.expense = GroupExpense.objects.create(
            group=cls.group, payer=cls.m_user, logged_by=cls.user,
            amount=Decimal('90.00'), date=date(2026, 11, 15), description="Dinner")
        GroupExpenseShare.objects.create(expense=cls.expense, member=cls.m_user,
                                         share=Decimal('45.00'))
        GroupExpenseShare.objects.create(expense=cls.expense, member=cls.m_ghost,
                                         share=Decimal('45.00'))
        cls.settlement = Settlement.objects.create(
            group=cls.group, from_member=cls.m_ghost, to_member=cls.m_user,
            amount=Decimal('10.00'), currency='EUR',
            date=date(2026, 11, 15), logged_by=cls.user)

    def setUp(self):
        super().setUp()
        # the token is the credential: everything below goes anonymous
        self.client.force_authenticate(user=None)
        raw, token_hash = generate_token()
        self.raw_token = raw
        self.m_ghost.view_token_hash = token_hash
        self.m_ghost.view_token_created_at = timezone.now()
        self.m_ghost.save(update_fields=['view_token_hash', 'view_token_created_at'])
        self.url = reverse('split:ghost-view', kwargs={'token': raw})

    def test_valid_token_returns_full_snapshot(self):
        """200 with all six sections: viewer, group (members inside),
        expenses, settlements, balances, transfers"""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data.keys()),
                         {'viewer', 'group', 'expenses', 'settlements',
                          'balances', 'transfers'})
        # the full group, not the ghost's slice: all three members are here
        self.assertEqual(len(response.data['group']['members']), 3)
        self.assertEqual(len(response.data['expenses']), 1)
        self.assertEqual(len(response.data['settlements']), 1)

    def test_viewer_is_the_ghost(self):
        """viewer is the member id this token belongs to, so the UI can
        mark "you" without knowing anything about the token"""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['viewer'], self.m_ghost.id)

    def test_balances_and_transfers_match_the_services(self):
        """the snapshot carries group_balances/who_owes_whom output
        unchanged against the seeded ledger: m_user +35 EUR, ghost
        -35 EUR, one 35.00 EUR transfer ghost -> m_user"""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # int member ids: keys are stringified only at JSON rendering,
        # so in response.data they are still ints
        self.assertEqual(response.data['balances'], {
            self.m_user.id: {'EUR': Decimal('35.00')},
            self.m_friend.id: {},  # no expenses: empty inner dict, still a key
            self.m_ghost.id: {'EUR': Decimal('-35.00')},
        })
        # TransferSerializer's DecimalField coerces to string during
        # serialization (DRF's COERCE_DECIMAL_TO_STRING default); balances
        # above is raw service output and keeps its Decimals. The JSON a
        # client receives is identical either way.
        self.assertEqual(response.data['transfers'], [{
            'from_member': self.m_ghost.id,
            'to_member': self.m_user.id,
            'currency': 'EUR',
            'amount': '35.00'}])

    def test_soft_deleted_expense_excluded_from_snapshot_and_balances(self):
        """the snapshot filters deleted_at in both the list and the ledger:
        deleting the dinner leaves only the ghost's 10 EUR settlement,
        flipping the transfer direction"""
        self.expense.deleted_at = timezone.now()
        self.expense.save(update_fields=['deleted_at'])
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['expenses']), 0)
        self.assertEqual(len(response.data['settlements']), 1)
        self.assertEqual(response.data['balances'], {
            self.m_user.id: {'EUR': Decimal('-10')},
            self.m_friend.id: {},
            self.m_ghost.id: {'EUR': Decimal('10')}})
        self.assertEqual(response.data['transfers'], [{
            'from_member': self.m_user.id, 'to_member': self.m_ghost.id,
            'currency': 'EUR', 'amount': '10.00'}])

    def test_rotated_token_is_404(self):
        """re-minting overwrites the hash: the old raw token is dead,
        exactly what phase 1 pinned at the storage layer"""
        _, new_hash = generate_token()
        self.m_ghost.view_token_hash = new_hash
        self.m_ghost.view_token_created_at = timezone.now()
        self.m_ghost.save(update_fields=['view_token_hash', 'view_token_created_at'])
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_garbage_token_is_404(self):
        url = reverse('split:ghost-view', kwargs={'token': 'garbage'})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_left_ghost_token_is_404(self):
        self.m_ghost.status = GroupMember.Status.LEFT
        self.m_ghost.save(update_fields=['status'])
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_write_methods_not_allowed(self):
        """the only method is get(): every write verb on this URL is 405
        regardless of token validity — there is no write code on this
        path for a token to reach"""
        for method in (self.client.post, self.client.put,
                       self.client.patch, self.client.delete):
            self.assertEqual(method(self.url, {}, format='json').status_code, 405)


class GhostViewTokenWriteTest(GroupExpenseViewTestBase):
    """
    View token anchor test: 
    a view token reads exactly one URL and grants nothing anywhere else. 
    Every write endpoint in the app — group create, 
    expense create/PUT/PATCH/DELETE, settlement create, leave,
    ghost member create, invite create/accept, receipt
    upload/delete/download/read, and token generation itself — must reject it
    however it travels, either via Authorization header or body field. 
    Explicitly test that the token is rejected on every write
    endpoint, don't rely on the frontend hiding the button.

    Expected verdict everywhere is 401, not 403 or 404: 
    requests go out anonymous and the token isn't a JWT, so it dies at
    authentication, before any view code runs. 
    Neither of these two is reachable with a token:
    403 = known user failing a permission, e.g. unverified email; 
    404 = logged-in non-member, the visibility rule
    
    The control test proves the token is genuinely live, so
    these 401s reject a *working* credential, not a dead one.

    Third layer of write protection, beside GhostWriteAccessTest (a
    ghost member row authorizes no writes) and GhostGroupViewTest's
    405 pin (the snapshot view has no write methods at all).
    """

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=None)
        raw, token_hash = generate_token()
        self.raw_token = raw
        self.m_ghost.view_token_hash = token_hash
        self.m_ghost.view_token_created_at = timezone.now()
        self.m_ghost.save(update_fields=['view_token_hash', 'view_token_created_at'])
        self.url = reverse('split:ghost-view', kwargs={'token': raw})

    def make_expense(self, payer, participants, amount='90.00', **kwargs):
        """expense with equal shares, the way the create view builds them"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=payer, logged_by=self.user,
            amount=Decimal(amount), date=date(2026, 10, 20),
            description="Dinner", **kwargs)
        members = sorted(participants, key=lambda m: m.id)
        shares = split_equal(expense.amount, len(members))
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=share)
            for member, share in zip(members, shares))
        return expense

    def detail_expense_url(self, expense):
        return reverse('split:expense-retrieveupdatedelete',
                        kwargs={'group_id': self.group.id, 'id': expense.id})
    
    def assert_token_grants_nothing(self, method, url, payload=None, format='json'):
        """both ways a token can travel, same verdict; multipart for the
        endpoints whose payload is a file"""
        header = getattr(self.client, method)(url, payload, format=format,
                                              HTTP_AUTHORIZATION=f'Bearer {self.raw_token}')
        body = getattr(self.client, method)(
            url, {**(payload or {}), 'view_token': self.raw_token}, format=format)
        self.assertEqual(header.status_code, 401)
        self.assertEqual(body.status_code, 401)

    # the actual tests from here onwards

    def test_control_the_token_itself_is_valid(self):
        """the read endpoint accepts this token: the 401s below reject a
        *working* credential, not a dead one"""
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_create_group_not_allowed(self):
        """group create is a write too — the only write endpoint not
        scoped under a group URL"""
        url = reverse('split:group-listcreate')
        self.assert_token_grants_nothing('post', url, {"name": "Nope", "currency": "EUR"})

    def test_create_expenses_not_allowed(self):
        """a fully valid expense payload: any rejection can only come
        from the auth gate"""
        expense_url = reverse('split:expense-listcreate',
                              kwargs={'group_id': self.group.id})
        payload = self.payload()
        self.assert_token_grants_nothing('post', expense_url, payload)

    def test_put_expenses_not_allowed(self):
        """replace a stored expense wholesale"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost])
        payload = {"amount": "60.00", "date": "2026-11-04",
                    "description": "Lunch", "payer": self.m_user.id,
                    "split": {"mode": "EQUAL",
                            "participants": [self.m_user.id, self.m_friend.id]}}
        self.assert_token_grants_nothing('put', self.detail_expense_url(expense), payload)
        
    def test_patch_expenses_not_allowed(self):
        """partial edit of a stored expense"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost])
        self.assert_token_grants_nothing('patch', self.detail_expense_url(expense), 
                                         {"amount": "60.00"})

    def test_delete_expenses_not_allowed(self):
        """soft-delete a stored expense"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend, self.m_ghost])
        self.assert_token_grants_nothing('delete', self.detail_expense_url(expense))

    def test_create_settlement_not_allowed(self):
        """record a payment between two members of the group"""
        url = reverse('split:settlement-listcreate', kwargs={'group_id': self.group.id})
        payload = {
            "amount": "30.00",
            "date": "2026-11-04",
            "from_member": self.m_friend.id,
            "to_member": self.m_user.id,
        }
        self.assert_token_grants_nothing('post', url, payload)

    def test_create_ghost_member_not_allowed(self):
        """adding another ghost"""
        url = reverse('split:ghost-member-create', kwargs={'group_id': self.group.id})
        payload = {"display_name": "Dad"}
        self.assert_token_grants_nothing('post', url, payload)

    def test_generate_view_token_not_allowed(self):
        """self-targeting: rotating a token *with* a token — the write
        a token-holder would most plausibly probe"""
        url = reverse('split:view-token-generate',
                      kwargs={'group_id': self.group.id, 'member_id': self.m_ghost.id})
        self.assert_token_grants_nothing('post', url)

    def test_leave_group_not_allowed(self):
        """leaving is a member-only write"""
        url = reverse('split:group-leave', kwargs={'group_id': self.group.id})
        self.assert_token_grants_nothing('post', url)

    def test_create_invite_not_allowed(self):
        """inviting sends mail. It's cost-bearing and member-only"""
        url = reverse('split:group-invite', kwargs={'group_id': self.group.id})
        self.assert_token_grants_nothing('post', url, {'email': 'someone@gmail.com'})

    def test_accept_invite_not_allowed(self):
        """accepting an invite with a view token as the credential"""
        url = reverse('split:accept-invitation', kwargs={'token': self.raw_token})
        self.assert_token_grants_nothing('post', url)

    def test_upload_receipt_not_allowed(self):
        """replacing a stored file is a write; multipart, because the
        payload is a file"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend])
        url = reverse('split:expense-receipt',
                      kwargs={'group_id': self.group.id, 'id': expense.id})
        self.assert_token_grants_nothing(
            'post', url, {'file': SimpleUploadedFile('receipt.jpg', b'x')},
            format='multipart')

    def test_download_and_delete_receipt_not_allowed(self):
        """download is private group data, delete is a write: the token
        reads exactly one URL, and neither of these is it"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend])
        url = reverse('split:expense-receipt',
                      kwargs={'group_id': self.group.id, 'id': expense.id})
        self.assert_token_grants_nothing('get', url)
        self.assert_token_grants_nothing('delete', url)

    def test_read_receipt_not_allowed(self):
        """the vision read is cost-bearing: a token must never trigger a
        model call. The model stays mocked, so a broken auth gate fails
        this test deterministically instead of phoning the real API"""
        expense = self.make_expense(self.m_user, [self.m_user, self.m_friend])
        url = reverse('split:expense-receipt-read',
                      kwargs={'group_id': self.group.id, 'id': expense.id})
        with patch('split.services.OpenAI'):
            self.assert_token_grants_nothing('post', url)


@override_settings(EMAIL_BACKEND='anymail.backends.test.EmailBackend')
class GroupInviteCreateTest(GroupExpenseViewTestBase):
    """creating and rotating group invites"""

    def setUp(self):
        super().setUp()
        self.url = reverse('split:group-invite', kwargs={'group_id': self.group.id})

    def invite(self, email):
        return self.client.post(self.url, {'email': email}, format='json')

    def test_create_stores_hash_and_returns_raw_token_once(self):
        response = self.invite('new@gmail.com')
        self.assertEqual(response.status_code, 201)
        invite = GroupInvite.objects.get()
        self.assertEqual(invite.group, self.group)
        self.assertEqual(invite.email, 'new@gmail.com')
        self.assertEqual(invite.invited_by, self.user)
        self.assertEqual(invite.token_hash, hash_token(response.data['token']))
        self.assertNotEqual(invite.token_hash, response.data['token'])
        self.assertIsNone(invite.accepted_at)
        self.assertIn('expires_at', response.data)

    def test_expiry_comes_from_invite_timeout(self):
        self.invite('new@gmail.com')
        invite = GroupInvite.objects.get()
        expected = timezone.now() + timedelta(seconds=settings.INVITE_TIMEOUT)
        self.assertLess(abs((invite.expires_at - expected).total_seconds()), 5)

    def test_active_member_email_400(self):
        # iexact: the case difference must not slip the address past the check
        response = self.invite('PUTRA@gmail.com')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(GroupInvite.objects.count(), 0)

    def test_left_member_can_be_reinvited(self):
        left = make_user('left@gmail.com', 'Left')
        GroupMember.objects.create(
            group=self.group, user=left, status=GroupMember.Status.LEFT)
        response = self.invite('left@gmail.com')
        self.assertEqual(response.status_code, 201)

    def test_member_of_another_group_is_invitable(self):
        response = self.invite('sari@gmail.com')
        self.assertEqual(response.status_code, 201)

    def test_invalid_email_400(self):
        response = self.invite('not-an-email')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(GroupInvite.objects.count(), 0)

    def test_reinvite_rotates_the_pending_row(self):
        first = self.invite('new@gmail.com').data['token']
        second = self.invite('NEW@gmail.com')  # iexact finds the pending row
        self.assertEqual(second.status_code, 201)
        self.assertEqual(GroupInvite.objects.count(), 1)
        invite = GroupInvite.objects.get()
        self.assertEqual(invite.token_hash, hash_token(second.data['token']))
        self.assertNotEqual(invite.token_hash, hash_token(first))

    def test_reinvite_after_accept_creates_a_new_row(self):
        self.invite('new@gmail.com')
        GroupInvite.objects.update(accepted_at=timezone.now())
        response = self.invite('new@gmail.com')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(GroupInvite.objects.count(), 2)
        self.assertEqual(GroupInvite.objects.filter(accepted_at__isnull=True).count(), 1)

    def test_non_member_caller_404(self):
        self.client.force_authenticate(user=self.outsider)
        response = self.invite('new@gmail.com')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(GroupInvite.objects.count(), 0)

    def test_invite_mail_carries_the_working_link(self):
        """the mailed link is the whole credential: the token in the
        mail body must be the same one the endpoint returned"""
        response = self.invite('new@gmail.com')
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ['new@gmail.com'])
        self.assertEqual(message.subject, settings.INVITE_EMAIL_SUBJECT)
        link = '{fe_url}/invite/{token}'.format(
            fe_url=settings.FRONTEND_URL, token=response.data['token'])
        self.assertIn(link, message.body)

    def test_invite_survives_a_mail_outage(self):
        """mail failure is logged, not raised — the invite row must
        survive even when sending blows up"""
        with patch('split.views.send_mail', side_effect=Exception('smtp down')):
            response = self.invite('new@gmail.com')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(GroupInvite.objects.count(), 1)

    @patch('rest_framework.throttling.ScopedRateThrottle.get_rate')
    def test_second_invite_throttled(self, mock):
        cache.clear()
        mock.return_value = '1/day'
        self.assertEqual(self.invite('a@gmail.com').status_code, 201)
        self.assertEqual(self.invite('b@gmail.com').status_code, 429)

    def test_rotation_resets_expiry(self):
        self.invite('new@gmail.com')
        GroupInvite.objects.update(expires_at=timezone.now() - timedelta(days=1))
        response = self.invite('new@gmail.com')
        self.assertEqual(response.status_code, 201)
        invite = GroupInvite.objects.get()
        expected = timezone.now() + timedelta(seconds=settings.INVITE_TIMEOUT)
        self.assertLess(abs((invite.expires_at - expected).total_seconds()), 5)

    def test_rotation_keeps_the_original_inviter(self):
        """invited_by records who issued the invite; a resend by
        another member must not rewrite that history"""
        self.invite('new@gmail.com')
        self.client.force_authenticate(user=self.friend)
        self.invite('new@gmail.com')
        self.assertEqual(GroupInvite.objects.get().invited_by, self.user)

    def test_missing_email_400(self):
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_unauthenticated_401(self):
        client = APIClient()
        response = client.post(self.url, {'email': 'new@gmail.com'}, format='json')
        self.assertEqual(response.status_code, 401)

    def test_unverified_403(self):
        self.client.force_authenticate(user=self.user)  # sets is_verified=True
        self.user.is_verified = False
        self.user.save(update_fields=['is_verified'])
        self.assertEqual(self.invite('new@gmail.com').status_code, 403)

    def test_left_member_caller_404(self):
        left = make_user('left@gmail.com', 'Left')
        GroupMember.objects.create(
            group=self.group, user=left, status=GroupMember.Status.LEFT)
        self.client.force_authenticate(user=left)
        self.assertEqual(self.invite('new@gmail.com').status_code, 404)

    def test_get_not_allowed_405(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)


class AcceptInvitationTest(GroupExpenseViewTestBase):
    """accepting group invites"""

    def setUp(self):
        super().setUp()
        self.raw = self.client.post(
            reverse('split:group-invite', kwargs={'group_id': self.group.id}),
            {'email': 'novia@gmail.com'}, format='json').data['token']
        self.invite = GroupInvite.objects.get()

    def accept(self, token=None):
        return self.client.post(
            reverse('split:accept-invitation', kwargs={'token': token or self.raw}))

    def test_accept_joins_the_holder_not_the_invited_email(self):
        """the link is the whole credential: sari (self.outsider) has no relation to
        novia@gmail.com, but she can join using novia's token. 
        Pinned on purpose, so an accidental re-tightening fails here"""
        self.client.force_authenticate(user=self.outsider)
        response = self.accept()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['group'], self.group.id)
        member = GroupMember.objects.get(group=self.group, user=self.outsider)
        self.assertEqual(member.status, GroupMember.Status.ACTIVE)
        self.invite.refresh_from_db()
        self.assertIsNotNone(self.invite.accepted_at)

    def test_second_accept_410(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.accept().status_code, 200)
        second = self.accept()
        self.assertEqual(second.status_code, 410)
        self.assertEqual(second.data['detail'], 'invite already used')
        self.assertEqual(
            GroupMember.objects.filter(group=self.group, user=self.outsider).count(), 1)

    def test_expired_invite_410(self):
        GroupInvite.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.client.force_authenticate(user=self.outsider)
        response = self.accept()
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.data['detail'], 'invite expired')
        self.assertFalse(
            GroupMember.objects.filter(group=self.group, user=self.outsider).exists())
        self.invite.refresh_from_db()
        self.assertIsNone(self.invite.accepted_at)

    def test_garbage_token_404(self):
        self.assertEqual(self.accept(token='garbage').status_code, 404)

    def test_rejoin_reactivates_the_same_row(self):
        left = make_user('left@gmail.com', 'Left')
        member = GroupMember.objects.create(
            group=self.group, user=left,
            status=GroupMember.Status.LEFT, left_at=timezone.now())
        joined_at_before = member.joined_at
        raw = self.client.post(
            reverse('split:group-invite', kwargs={'group_id': self.group.id}),
            {'email': 'left@gmail.com'}, format='json').data['token']
        self.client.force_authenticate(user=left)
        self.assertEqual(
            self.client.post(reverse('split:accept-invitation',
                                     kwargs={'token': raw})).status_code, 200)
        member.refresh_from_db()
        self.assertEqual(member.status, GroupMember.Status.ACTIVE)
        self.assertIsNone(member.left_at)
        # same row, original join date: history stays continuous
        self.assertEqual(member.joined_at, joined_at_before)
        self.assertEqual(GroupMember.objects.filter(group=self.group, user=left).count(), 1)

    def test_already_active_member_is_idempotent(self):
        """self.user is already an active member of this group; the
        invite is still consumed, no second row appears"""
        count = self.group.members.count()
        response = self.accept()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.group.members.count(), count)
        self.invite.refresh_from_db()
        self.assertIsNotNone(self.invite.accepted_at)

    def test_accept_moves_no_balances(self):
        """the ledger no-op: joining changes no numbers. The newcomer
        appears in the balance dict (zero-expense members are listed
        by design), so compare per existing member"""
        self.post()  # one expense with shares, so balances are non-empty
        before = group_balances(self.group)
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.accept().status_code, 200)
        after = group_balances(self.group)
        for member_id, balances in before.items():
            self.assertEqual(after[member_id], balances)
        newcomer = GroupMember.objects.get(group=self.group, user=self.outsider)
        self.assertEqual(after[newcomer.id], {})

    def test_unauthenticated_401(self):
        client = APIClient()
        response = client.post(
            reverse('split:accept-invitation', kwargs={'token': self.raw}))
        self.assertEqual(response.status_code, 401)

    def test_unverified_403(self):
        stranger = make_user('stranger@gmail.com')
        self.client.force_authenticate(user=stranger)  # sets is_verified=True
        stranger.is_verified = False
        stranger.save(update_fields=['is_verified'])
        self.assertEqual(self.accept().status_code, 403)

    def test_rotated_away_token_404(self):
        """the previous link dies: rotation replaced the hash, so the
        pre-rotation token matches no row at all"""
        self.client.post(
            reverse('split:group-invite', kwargs={'group_id': self.group.id}),
            {'email': self.invite.email}, format='json')  # rotate
        self.client.force_authenticate(user=self.outsider)
        response = self.accept(token=self.raw)
        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            GroupMember.objects.filter(group=self.group, user=self.outsider).exists())

    def test_used_wins_over_expired(self):
        """a consumed invite that has also gone stale reports as used:
        the accepted_at check runs first"""
        self.client.force_authenticate(user=self.outsider)
        self.accept()
        GroupInvite.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        response = self.accept()
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.data['detail'], 'invite already used')


class GroupInviteConstraintTest(TestCase):
    """unique_group_email_pending at the model level: the constraint
    the view's rotate-or-create leans on"""

    def setUp(self):
        self.user = make_user("dewi@gmail.com", "Dewi")
        self.group = ExpenseGroup.objects.create(
            name="Trip", currency="EUR", created_by=self.user)
        self.other_group = ExpenseGroup.objects.create(
            name="Flat", currency="IDR", created_by=self.user)
        self.invite = GroupInvite.objects.create(
            group=self.group, email='new@gmail.com', invited_by=self.user,
            token_hash='a' * 64,
            expires_at=timezone.now() + timedelta(seconds=604800))

    def test_second_pending_row_same_group_email_rejected(self):
        with self.assertRaises(IntegrityError):
            GroupInvite.objects.create(
                group=self.group, email='new@gmail.com', invited_by=self.user,
                token_hash='b' * 64,
                expires_at=timezone.now() + timedelta(seconds=1))

    def test_same_email_pending_in_another_group_is_fine(self):
        GroupInvite.objects.create(
            group=self.other_group, email='new@gmail.com', invited_by=self.user,
            token_hash='c' * 64,
            expires_at=timezone.now() + timedelta(seconds=1))

    def test_new_row_after_acceptance_is_fine(self):
        self.invite.accepted_at = timezone.now()
        self.invite.save(update_fields=['accepted_at'])
        GroupInvite.objects.create(
            group=self.group, email='new@gmail.com', invited_by=self.user,
            token_hash='d' * 64,
            expires_at=timezone.now() + timedelta(seconds=1))


class LeaveGroupTest(GroupExpenseViewTestBase):
    """leaving a group and the outstanding-balance guard"""

    def setUp(self):
        super().setUp()
        self.url = reverse('split:group-leave', kwargs={'group_id': self.group.id})

    def make_expense(self, payer, participants, amount='90.00', **kwargs):
        """expense with equal shares, the way the create view builds them"""
        expense = GroupExpense.objects.create(
            group=self.group, payer=payer, logged_by=self.user,
            amount=Decimal(amount), date=date(2026, 10, 20),
            description="Dinner", **kwargs)
        members = sorted(participants, key=lambda m: m.id)
        shares = split_equal(expense.amount, len(members))
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=share)
            for member, share in zip(members, shares))
        return expense

    def settle(self, from_member, to_member, amount, currency='EUR'):
        return Settlement.objects.create(
            group=self.group, from_member=from_member, to_member=to_member,
            amount=Decimal(amount), currency=currency, date=date(2026, 10, 21),
            logged_by=self.user)

    # the actual tests from here onwards

    def test_zero_balance_leaves(self):
        """a member with an empty balance dict leaves: 204, LEFT, left_at
        set, and the group disappears from their list"""
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 204)
        self.m_user.refresh_from_db()
        self.assertEqual(self.m_user.status, GroupMember.Status.LEFT)
        self.assertIsNotNone(self.m_user.left_at)
        listing = self.client.get(reverse('split:group-listcreate'))
        self.assertEqual([g['id'] for g in listing.data['results']], [])

    def test_owing_blocks_leave(self):
        """a negative balance blocks: 400, the body carries exactly the
        outstanding per-currency amounts, and the member stays ACTIVE"""
        self.make_expense(self.m_friend, [self.m_user, self.m_friend], '90.00')
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['detail'],
                         'cannot leave with an outstanding balance')
        self.assertEqual(response.data['balances'], {'EUR': Decimal('-45.00')})
        self.m_user.refresh_from_db()
        self.assertEqual(self.m_user.status, GroupMember.Status.ACTIVE)
        self.assertIsNone(self.m_user.left_at)

    def test_being_owed_blocks_leave(self):
        """a positive balance blocks too: money is owed *to* the leaver"""
        self.make_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['balances'], {'EUR': Decimal('45.00')})

    def test_settled_up_leaves(self):
        """settlements count toward the guard: the payer of a fully
        repaid expense can leave"""
        self.make_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        self.settle(self.m_friend, self.m_user, '45.00')
        self.assertEqual(self.client.post(self.url).status_code, 204)

    def test_settlement_only_blocks_leave(self):
        """a settlement alone can be the debt: no expenses anywhere, the
        leaver sent 45.00 and is still owed it — blocked. Pins the
        blocking direction of "settlements included"; the settled-up
        test above pins the unblocking one"""
        self.settle(self.m_user, self.m_friend, '45.00')
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['balances'], {'EUR': Decimal('45.00')})

    def test_soft_deleted_expense_unblocks_leave(self):
        """the guard reads the same live rows as balances: soft-deleting
        the expense that caused the block reopens the door"""
        expense = self.make_expense(self.m_friend, [self.m_user, self.m_friend], '90.00')
        self.assertEqual(self.client.post(self.url).status_code, 400)
        expense.deleted_at = timezone.now()
        expense.save(update_fields=['deleted_at'])
        self.assertEqual(self.client.post(self.url).status_code, 204)

    def test_nonzero_in_one_currency_blocks(self):
        """an outstanding IDR debt blocks even though the EUR key sits at
        exactly 0.00, and the 400 body carries only the outstanding ones"""
        self.make_expense(self.m_user, [self.m_user, self.m_friend], '90.00')
        self.settle(self.m_friend, self.m_user, '45.00')
        self.make_expense(self.m_friend, [self.m_user, self.m_friend],
                          '150000.00', currency='IDR')
        # the zero EUR key is real, so the block genuinely ignored it
        self.assertEqual(group_balances(self.group)[self.m_user.id],
                         {'EUR': Decimal('0'), 'IDR': Decimal('-75000')})
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['balances'], {'IDR': Decimal('-75000.00')})

    def test_leave_moves_no_balances(self):
        """ledger no-op: leaving touches no numbers, and the LEFT member
        keeps their key and empty dict"""
        self.make_expense(self.m_friend, [self.m_friend, self.m_ghost], '90.00')
        before = group_balances(self.group)
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.assertEqual(group_balances(self.group), before)
        self.assertEqual(group_balances(self.group)[self.m_user.id], {})

    def test_second_leave_404(self):
        """the visibility rule: a LEFT caller no longer matches get_group"""
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.assertEqual(self.client.post(self.url).status_code, 404)

    def test_non_member_404(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.post(self.url).status_code, 404)

    def test_unauthenticated_401(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post(self.url).status_code, 401)

    def test_unverified_403(self):
        self.client.force_authenticate(user=self.user)  # sets is_verified=True
        self.user.is_verified = False
        self.user.save(update_fields=['is_verified'])
        self.assertEqual(self.client.post(self.url).status_code, 403)

    def test_get_not_allowed_405(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_rejoin_loop_through_invite(self):
        """leave -> re-invite -> accept reactivates the same row: the loop
        that is already built, pinned end to end through real endpoints"""
        self.assertEqual(self.client.post(self.url).status_code, 204)
        # the leaver is no longer active, so the re-invite must come from
        # another active member — that's the rejoin path by design
        self.client.force_authenticate(user=self.friend)
        raw = self.client.post(
            reverse('split:group-invite', kwargs={'group_id': self.group.id}),
            {'email': 'dewi@gmail.com'}, format='json').data['token']
        self.client.force_authenticate(user=self.user)
        self.assertEqual(self.client.post(
            reverse('split:accept-invitation', kwargs={'token': raw})).status_code, 200)
        self.m_user.refresh_from_db()
        self.assertEqual(self.m_user.status, GroupMember.Status.ACTIVE)
        self.assertIsNone(self.m_user.left_at)

    # --- leaving as the last active real member ----------------------
    # decision: allowed, and it archives the group. archived_at marks
    # "zero active real members". Blocking was rejected: with no
    # archive/delete-group endpoint it would trap the last member

    def solo_group(self):
        """a group where the caller is the only real member, plus a
        ghost: ghosts neither block the leave nor count as remaining"""
        group = ExpenseGroup.objects.create(
            name="Solo", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user)
        GroupMember.objects.create(group=group, display_name="Mom")
        return group

    def test_last_real_member_leave_archives_group(self):
        group = self.solo_group()
        response = self.client.post(
            reverse('split:group-leave', kwargs={'group_id': group.id}))
        self.assertEqual(response.status_code, 204)
        group.refresh_from_db()
        self.assertIsNotNone(group.archived_at)
        member = group.members.get(user=self.user)
        self.assertEqual(member.status, GroupMember.Status.LEFT)

    def test_leave_with_another_real_member_doesnt_archive(self):
        """m_friend stays active in self.group, so no archive"""
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.group.refresh_from_db()
        self.assertIsNone(self.group.archived_at)

    def test_archived_group_still_serves_ghost_snapshot(self):
        """pinned policy: the ghost link outlives the group's active
        membership — rotating a token needs a real member, reading
        doesn't. Revisit if a manual archive endpoint ever arrives"""
        group = self.solo_group()
        ghost = group.members.get(user__isnull=True)
        raw, token_hash = generate_token()
        ghost.view_token_hash = token_hash
        ghost.view_token_created_at = timezone.now()
        ghost.save(update_fields=['view_token_hash', 'view_token_created_at'])
        self.assertEqual(self.client.post(
            reverse('split:group-leave', kwargs={'group_id': group.id})).status_code, 204)
        self.client.force_authenticate(user=None)
        response = self.client.get(
            reverse('split:ghost-view', kwargs={'token': raw}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['group']['id'], group.id)
        # the snapshot is honest about the group's state
        self.assertIsNotNone(response.data['group']['archived_at'])

    def test_pending_invite_accept_unarchives(self):
        """the only path back into an archived group: an invite minted
        before the leave, accepted within its window — the group comes
        back to life together with the member"""
        group = self.solo_group()
        raw = self.client.post(
            reverse('split:group-invite', kwargs={'group_id': group.id}),
            {'email': 'putra@gmail.com'}, format='json').data['token']
        self.assertEqual(self.client.post(
            reverse('split:group-leave', kwargs={'group_id': group.id})).status_code, 204)
        group.refresh_from_db()
        self.assertIsNotNone(group.archived_at)
        self.client.force_authenticate(user=self.friend)
        response = self.client.post(
            reverse('split:accept-invitation', kwargs={'token': raw}))
        self.assertEqual(response.status_code, 200)
        group.refresh_from_db()
        self.assertIsNone(group.archived_at)
        member = group.members.get(user=self.friend)
        self.assertEqual(member.status, GroupMember.Status.ACTIVE)

    def test_reactivation_revives_archived_group(self):
        """the other member outcome: a LEFT row accepting into an
        archived group reactivates and revives it — the unarchive tail
        runs on both branches, this pins the reactivation one. Ending
        with a fresh leave re-archives, so revival isn't one-way"""
        # friend leaves while the caller still keeps the group live
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.m_friend.refresh_from_db()
        self.assertEqual(self.m_friend.status, GroupMember.Status.LEFT)
        self.assertIsNotNone(self.m_friend.left_at)
        joined_at_before = self.m_friend.joined_at

        # caller invites the leaver, then leaves as the last member
        self.client.force_authenticate(user=self.user)
        raw = self.client.post(
            reverse('split:group-invite', kwargs={'group_id': self.group.id}),
            {'email': 'putra@gmail.com'}, format='json').data['token']
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.group.refresh_from_db()
        self.assertIsNotNone(self.group.archived_at)
        archived_first = self.group.archived_at

        # the LEFT row comes back to life together with the group
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.client.post(
            reverse('split:accept-invitation', kwargs={'token': raw})).status_code, 200)
        self.m_friend.refresh_from_db()
        self.assertEqual(self.m_friend.status, GroupMember.Status.ACTIVE)
        self.assertIsNone(self.m_friend.left_at)
        # same row, original join date
        self.assertEqual(self.m_friend.joined_at, joined_at_before)
        self.assertEqual(
            self.group.members.filter(user=self.friend).count(), 1)
        self.group.refresh_from_db()
        self.assertIsNone(self.group.archived_at)

        # full cycle: leaving as the last member again re-archives
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.group.refresh_from_db()
        self.assertIsNotNone(self.group.archived_at)
        self.assertGreater(self.group.archived_at, archived_first)

    def test_two_real_members_leaving_in_turn_archives_at_the_second(self):
        """the realistic two-person story: the first leave has someone
        to hand the group to, the second doesn't"""
        self.client.force_authenticate(user=self.friend)
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.group.refresh_from_db()
        self.assertIsNone(self.group.archived_at)
        self.client.force_authenticate(user=self.user)
        self.assertEqual(self.client.post(self.url).status_code, 204)
        self.group.refresh_from_db()
        self.assertIsNotNone(self.group.archived_at)
