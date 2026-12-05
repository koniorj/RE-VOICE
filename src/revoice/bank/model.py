"""Typy danych fikcyjnego banku. Kwoty w groszach (int), żeby uniknąć błędów zmiennoprzecinkowych."""

from enum import Enum


class CardStatus(Enum):
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"
    EXPIRED = "EXPIRED"

class CardType(Enum):
    DEBET = "DEBET"
    CREDIT = "CREDIT"

class AccountStatus(Enum):
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"
    CLOSED = "CLOSED"


class TransactionStatus(Enum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class TransactionType(Enum):
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    TRANSFER = "TRANSFER"
    BILL_PAYMENT = "BILL_PAYMENT"

class LimitType(Enum):
    ATM = "ATM"
    CARD = "CARD"
    ONLINE = "ONLINE"


DEFAULT_LIMITS = {LimitType.ATM: 100_000, LimitType.CARD: 500_000, LimitType.ONLINE: 300_000}
LIMIT_RANGES = {
    LimitType.ATM: (10_000, 1_000_000),
    LimitType.CARD: (10_000, 5_000_000),
    LimitType.ONLINE: (10_000, 2_000_000),
}


class BillStatus(Enum):
    UNPAID = "UNPAID"
    PAID = "PAID"

class Customer:

    def __init__(self, customer_id, first_name, last_name):
        self.customer_id = customer_id
        self.first_name = first_name
        self.last_name = last_name

        self.accounts = []
        self.bills = []

    def get_accounts(self):
        return self.accounts

    def add_account(self, account):
        if account not in self.accounts:
            self.accounts.append(account)

    def get_cards(self):
        return [
            card
            for account in self.accounts
            for card in account.cards
        ]

    def get_transactions(self):
        return [
            transaction
            for account in self.accounts
            for transaction in account.transactions
        ]

    def get_bills(self):
        return self.bills

    def add_bill(self, bill):
        if bill not in self.bills:
            self.bills.append(bill)

class Account:

    def __init__(self, account_id, balance=0, currency="PLN"):
        self.account_id = account_id
        self.balance = balance
        self.currency = currency
        self.status = AccountStatus.ACTIVE
        self.cards = []
        self.transactions = []

    @staticmethod
    def _validate_amount(amount):
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ValueError("Amount must be a positive integer")

    def get_balance(self):
        return self.balance

    def deposit(self, amount: int):
        self._validate_amount(amount)
        if not self.is_active():
            raise ValueError("Account is not active")
        self.balance += amount

    def withdraw(self, amount: int):
        self._validate_amount(amount)
        if not self.is_active():
            raise ValueError("Account is not active")
        if not self.has_sufficient_funds(amount):
            raise ValueError("Insufficient funds")
        self.balance -= amount

    def has_sufficient_funds(self, amount: int):
        return self.balance >= amount

    def is_active(self):
        return self.status == AccountStatus.ACTIVE

    def add_card(self, card):
        if card not in self.cards:
            self.cards.append(card)

    def add_transaction(self, transaction):
        self.transactions.append(transaction)

class Card:

    def __init__(self, card_id, last_four_digits, account, limits=None, *, card_type=None, credit_limit=0):
        self.card_id = card_id
        raw_type = card_type or str(card_id).split("-")[0]
        if isinstance(raw_type, CardType):
            self.card_type = raw_type
        else:
            normalized = str(raw_type).lower()
            self.card_type = CardType.DEBET if normalized in {"debit", "debet", "debetowa"} else (
                CardType.CREDIT if normalized in {"credit", "kredyt", "kredytowa"} else None
            )
        if self.card_type is None:
            raise ValueError("card_type must identify a debit or credit card")
        self.last_four_digits = last_four_digits
        self.account = account
        self.status = CardStatus.ACTIVE
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        self.credit_limit = credit_limit
        self.credit_used = 0
        if self.card_type == CardType.DEBET and credit_limit != 0:
            raise ValueError("Debit card cannot have a credit limit")

    def is_blocked(self):
        return self.status == CardStatus.BLOCKED

    def is_active(self):
        return self.status == CardStatus.ACTIVE

    def block(self):
        if self.status == CardStatus.EXPIRED:
            raise ValueError("Expired card cannot be blocked")
        if self.is_blocked():
            raise ValueError("Card is already blocked")

        self.status = CardStatus.BLOCKED

    def unblock(self):
        if self.status == CardStatus.EXPIRED:
            raise ValueError("Expired card cannot be unblocked")
        if self.is_active():
            raise ValueError("Card is already blocked")

        self.status = CardStatus.ACTIVE

    def get_last_four_digits(self):
        return self.last_four_digits

    def get_available_credit(self):
        return self.credit_limit - self.credit_used

    def has_sufficient_credit(self, amount):
        return self.get_available_credit() >= amount

    def use_credit(self, amount):
        Account._validate_amount(amount)

        if self.card_type != CardType.CREDIT:
            raise ValueError("This is not a credit card")

        if not self.has_sufficient_credit(amount):
            raise ValueError("Credit limit exceeded")

        self.credit_used += amount

    def repay_credit(self, amount):
        Account._validate_amount(amount)

        if self.card_type != CardType.CREDIT:
            raise ValueError("This is not a credit card")

        self.credit_used -= amount

    def get_limit(self, limit_type: LimitType):
        return self.limits[limit_type]

    def get_limits(self):
        return dict(self.limits)

    def set_limit(self, limit_type: LimitType, amount: int):
        if self.status == CardStatus.EXPIRED:
            raise ValueError("Expired card limit cannot be changed")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ValueError("Amount must be a positive integer")
        low, high = LIMIT_RANGES[limit_type]
        if not low <= amount <= high:
            raise ValueError("Limit out of range")
        self.limits[limit_type] = amount

    def get_type(self):
        return self.card_type

class Transaction:

    def __init__(self, transaction_id, amount: int, description, transaction_type, status=TransactionStatus.COMPLETED, card_id=None):
        self.transaction_id = transaction_id
        self.card_id = card_id  # karta użyta do transakcji (None: operacja na koncie)
        self.amount = amount
        self.description = description
        self.transaction_type = transaction_type
        self.status = status

    def get_details(self):
        return {"transaction_id": self.transaction_id,
                "amount": f"{self.amount / 100:.2f} zł",
                "description": self.description,
                "card_id": self.card_id,
                "transaction_type": self.transaction_type.value,
                "status": self.status.value}

    def is_completed(self):
        return self.status == TransactionStatus.COMPLETED

    def is_pending(self):
        return self.status == TransactionStatus.PENDING

    def cancel(self):
        if not self.is_pending():
            raise ValueError("Only pending transactions can be cancelled")
        self.status = TransactionStatus.CANCELLED

    def complete(self):
        if not self.is_pending():
            raise ValueError("Transaction is not pending")
        self.status = TransactionStatus.COMPLETED




class Bill:

    def __init__(self, bill_id, customer_id, recipient, amount, due_date):
        self.bill_id = bill_id
        self.customer_id = customer_id
        self.recipient = recipient
        self.amount = amount
        self.due_date = due_date
        self.status = BillStatus.UNPAID

    def is_paid(self):
        return self.status == BillStatus.PAID

    def mark_as_paid(self):
        if self.is_paid():
            raise ValueError("Bill already paid")

        self.status = BillStatus.PAID

    def get_details(self):
        return {"bill_id": self.bill_id,
                "customer_id": self.customer_id,
                "recipient": self.recipient,
                "amount": f"{self.amount / 100:.2f} zł",
                "due_date": self.due_date,
                "is_paid": self.status.value}
