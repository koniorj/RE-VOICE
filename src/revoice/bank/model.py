"""Typy danych fikcyjnego banku. Kwoty w groszach (int), żeby uniknąć błędów zmiennoprzecinkowych."""

from enum import Enum


class CardStatus(Enum):
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"
    EXPIRED = "EXPIRED"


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

    def __init__(self, card_id, last_four_digits, account):
        self.card_id = card_id
        self.last_four_digits = last_four_digits
        self.account = account
        self.status = CardStatus.ACTIVE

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


class Transaction:

    def __init__(self, transaction_id, amount: int, description, transaction_type, status=TransactionStatus.COMPLETED):
        self.transaction_id = transaction_id
        self.amount = amount
        self.description = description
        self.transaction_type = transaction_type
        self.status = status

    def get_details(self):
        return {"transaction_id": self.transaction_id,
                "amount": f"{self.amount / 100:.2f} zł",
                "description": self.description,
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
