"""Typy danych fikcyjnego banku. Kwoty w groszach (int), żeby uniknąć błędów zmiennoprzecinkowych."""

from uuid import uuid4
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

    def __init__(self, transaction_id, amount, description, transaction_type, status=TransactionStatus.COMPLETED):
        self.transaction_id = transaction_id
        self.amount = amount
        self.description = description
        self.transaction_type = transaction_type
        self.status = status

    def get_details(self):
        return {"transaction_id": self.transaction_id,
                "amount": self.amount,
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
                "amount": self.amount,
                "due_date": self.due_date,
                "is_paid": self.status.value}





class BankService:

    def __init__(self):
        self.customers = {}
        self.accounts = {}
        self.cards = {}
        self.transactions = {}
        self.bills = {}

    def add_customer(self, customer):
        self.customers[customer.customer_id] = customer

    def add_account(self, customer_id, account):
        customer = self.customers.get(customer_id)

        if customer is None:
            raise ValueError("Customer not found")

        self.accounts[account.account_id] = account
        customer.add_account(account)

    def add_card(self, card):
        self.cards[card.card_id] = card
        card.account.add_card(card)

    def add_bill(self, bill):
        customer = self.customers.get(bill.customer_id)
        if customer is None:
            raise ValueError("Customer not found")
        self.bills[bill.bill_id] = bill
        customer.add_bill(bill)

    def _get_account(self, account_id):
        account = self.accounts.get(account_id)
        if account is None:
            raise ValueError("Account not found")
        return account

    def _get_card(self, card_id):
        card = self.cards.get(card_id)
        if card is None:
            raise ValueError("Card not found")
        return card

    def _create_transaction(self, account, amount, description, transaction_type):
        transaction = Transaction(
            transaction_id=str(uuid4()),
            amount=amount,
            description=description,
            transaction_type=transaction_type
        )
        self.transactions[transaction.transaction_id] = transaction
        account.add_transaction(transaction)
        return transaction

    def get_balance(self, account_id):
        account = self._get_account(account_id)
        return account.get_balance()

    def get_transactions(self, account_id):
        account = self._get_account(account_id)
        return account.transactions

    def deposit(self, account_id, amount):
        account = self._get_account(account_id)
        account.deposit(amount)
        return self._create_transaction(account, amount, "Cash deposit", TransactionType.DEPOSIT)

    def withdraw(self, account_id, amount):
        account = self._get_account(account_id)
        account.withdraw(amount)
        return self._create_transaction(account, amount, "Cash withdrawal", TransactionType.WITHDRAWAL)

    def block_card(self, card_id):
        card = self._get_card(card_id)
        card.block()

    def unblock_card(self, card_id):
        card = self._get_card(card_id)
        card.unblock()

    def transfer(self, source_id, destination_id, amount):
        source = self._get_account(source_id)
        destination = self._get_account(destination_id)

        if source_id == destination_id:
            raise ValueError("Cannot transfer to the same account")

        if source.currency != destination.currency:
            raise ValueError("Account currencies do not match")

        if not source.is_active() or not destination.is_active():
            raise ValueError("Both accounts must be active")

        if not source.has_sufficient_funds(amount):
            raise ValueError("Insufficient funds")

        source._validate_amount(amount)

        source.withdraw(amount)
        destination.deposit(amount)

        transaction = self._create_transaction(source, amount, f"Transfer to {destination_id}", TransactionType.TRANSFER)

        return transaction

    def pay_bill(self, account_id, bill_id):
        account = self._get_account(account_id)
        bill = self.bills.get(bill_id)

        if bill is None:
            raise ValueError("Bill not found")

        if bill.is_paid():
            raise ValueError("Bill already paid")

        customer = self.customers.get(bill.customer_id)
        if customer is None:
            raise ValueError("Customer not found")
        if account not in customer.get_accounts():
            raise ValueError("This account does not belong to this customer")

        if not account.has_sufficient_funds(bill.amount):
            raise ValueError("Insufficient funds")

        account.withdraw(bill.amount)
        bill.mark_as_paid()

        return self._create_transaction(account, bill.amount,f"Bill payment: {bill.recipient}", TransactionType.BILL_PAYMENT)

    def get_customer_bills(self, customer_id):
        customer = self.customers.get(customer_id)
        if customer is None:
            raise ValueError("Customer not found")
        return customer.get_bills()

    def get_unpaid_bills(self, customer_id):
        customer = self.customers.get(customer_id)
        if customer is None:
            raise ValueError("Customer not found")
        return [bill for bill in self.bills.values() if not bill.is_paid()]