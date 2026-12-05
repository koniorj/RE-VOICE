"""Symulowany system bankowy (fikcyjny klient, bez prawdziwych danych).

To jedyne źródło prawdy o stanie. Asystent może mówić tylko to, co wynika z wyników
zwracanych przez tę klasę. Operacje zmieniające stan są dwufazowe:

    propose() -> PENDING  ->  confirm() -> EXECUTED | FAILED
                          ->  cancel()  -> CANCELLED

Przed confirm() stan banku się nie zmienia. Po EXECUTED cancel() jest odrzucane
(BankError "already_executed"), a cofnięcie to osobna operacja (UNDO_KIND).
"""
from uuid import uuid4

from .model import Customer, Account, Card, Bill, Transaction, TransactionType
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