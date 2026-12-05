"""Symulowany system bankowy (fikcyjny klient, bez prawdziwych danych).

To jedyne źródło prawdy o stanie. Asystent może mówić tylko to, co wynika z wyników
zwracanych przez tę klasę. Operacje zmieniające stan są dwufazowe:

    propose() -> PENDING  ->  confirm() -> EXECUTED | FAILED
                          ->  cancel()  -> CANCELLED

Przed confirm() stan banku się nie zmienia. Po EXECUTED cancel() jest odrzucane
(BankError "already_executed"), a cofnięcie to osobna operacja (UNDO_KIND).
"""

from uuid import uuid4
from datetime import date

from .model import LimitType, Customer, Account, Card, Bill, Transaction, TransactionType, CardType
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

    def get_card_limits(self, card_id):
        return self._get_card(card_id).get_limits()

    def set_card_limit(self, card_id, limit_type, amount):
        self._get_card(card_id).set_limit(limit_type, amount)

    def get_card_transactions(self, card_id):
        card = self._get_card(card_id)
        return [t for t in card.account.transactions if t.card_id == card_id]

    def card_payment(self, card_id, amount, description):
        """Płatność kartą: karta aktywna, kwota w dziennym limicie kartowym, środki na koncie."""
        card = self._get_card(card_id)
        if not card.is_active():
            raise ValueError("Card is not active")
        if amount > card.get_limit(LimitType.CARD):
            raise ValueError("Daily limit exceeded")
        account = card.account
        account._validate_amount(amount)

        if card.card_type == CardType.DEBET:
            account.withdraw(amount)
        elif card.card_type == CardType.CREDIT:
            card.use_credit(amount)
        else:
            raise ValueError("Unknown card type")

        transaction = self._create_transaction(account, -amount, description, TransactionType.WITHDRAWAL)
        transaction.card_id = card_id
        return transaction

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
        if customer is None or account not in customer.get_accounts():
            raise ValueError("This account does not belong to this customer")
        if not account.has_sufficient_funds(bill.amount):
            raise ValueError("Insufficient funds")
        account.withdraw(bill.amount)
        bill.mark_as_paid()
        return self._create_transaction(account, -bill.amount, f"Bill payment: {bill.recipient}", TransactionType.BILL_PAYMENT)

    def pay_bill_with_card(self, card_id, bill_id):
        card = self._get_card(card_id)
        bill = self.bills.get(bill_id)

        if bill is None:
            raise ValueError("Bill not found")

        if bill.is_paid():
            raise ValueError("Bill already paid")

        if not card.is_active():
            raise ValueError("Card is not active")

        customer = self.customers.get(bill.customer_id)

        if customer is None:
            raise ValueError("Customer not found")

        if card.account not in customer.get_accounts():
            raise ValueError("This card does not belong to this customer")

        transaction = self.card_payment(
            card.card_id,
            bill.amount,
            f"Bill payment: {bill.recipient}"
        )

        bill.mark_as_paid()
        return transaction

    def pay_all_bills_with_card(self, card_id, customer_id):
        card = self._get_card(card_id)
        if not card.is_active():
            raise ValueError("Card is not active")
        customer = self.customers.get(customer_id)
        if customer is None or card.account not in customer.get_accounts():
            raise ValueError("This card does not belong to this customer")
        bills = [bill for bill in customer.get_bills() if not bill.is_paid()]
        total = sum(bill.amount for bill in bills)
        if total > card.get_limit(LimitType.CARD):
            raise ValueError("Daily limit exceeded")
        if card.card_type == CardType.DEBET and not card.account.has_sufficient_funds(total):
            raise ValueError("Insufficient funds")
        if card.card_type == CardType.CREDIT and not card.has_sufficient_credit(total):
            raise ValueError("Credit limit exceeded")
        for bill in bills:
            self.pay_bill_with_card(card_id, bill.bill_id)

    def repay_credit_card(self, account_id, card_id, amount):
        account = self._get_account(account_id)
        card = self._get_card(card_id)

        if card.account != account:
            raise ValueError("Card does not belong to this account")

        account._validate_amount(amount)

        account.withdraw(amount)
        card.repay_credit(amount)

        return self._create_transaction(account,-amount,"Credit card repayment", TransactionType.WITHDRAWAL)

    def pay_all_bills(self, account_id, customer_id):
        account = self._get_account(account_id)
        customer = self.customers.get(customer_id)
        if customer is None:
            raise ValueError("Customer not found")
        if account not in customer.get_accounts():
            raise ValueError("This account does not belong to this customer")

        unpaid = [b for b in customer.get_bills() if not b.is_paid()]
        if not unpaid:
            raise ValueError("No unpaid bills")

        total_amount = sum(b.amount for b in unpaid)
        if not account.has_sufficient_funds(total_amount):
            raise ValueError("Insufficient funds")

        transactions = []
        for bill in unpaid:
            transactions.append(self.pay_bill(account_id, bill.bill_id))
        return transactions
    
    def get_customer_bills(self, customer_id):
        customer = self.customers.get(customer_id)
        if customer is None:
            raise ValueError("Customer not found")
        return customer.get_bills()

    def get_unpaid_bills(self, customer_id):
        customer = self.customers.get(customer_id)
        if customer is None:
            raise ValueError("Customer not found")
        return [bill for bill in customer.get_bills() if not bill.is_paid()]


class BankingService:
    """Adapter dialogu nad modelem domenowym z jawnym propose/confirm/cancel."""

    def __init__(self):
        self.domain = BankService()
        self.customer = Customer("customer-1", "Ewa", "Kowalska")
        self.account = Account("account-1", balance=450_050, currency="PLN")
        self.domain.add_customer(self.customer)
        self.domain.add_account(self.customer.customer_id, self.account)
        self.debit = Card("card-debit", "4321", self.account, card_type="debit")
        self.credit = Card("card-credit", "8765", self.account, card_type="credit")
        self.domain.add_card(self.debit)
        self.domain.add_card(self.credit)
        self.domain.add_bill(Bill("bill-energy", self.customer.customer_id, "prądu", 18_740, "2026-12-20"))
        self.domain.add_bill(Bill("bill-water", self.customer.customer_id, "wody", 9_250, "2026-12-22"))
        self.atm_limit = 1000
        self.pending = None
        self.last_action = "System uruchomiony"
        self.domain._create_transaction(self.account, -12_450, "Sklep spożywczy", TransactionType.WITHDRAWAL)
        self.domain._create_transaction(self.account, 520_000, "Wynagrodzenie", TransactionType.DEPOSIT)

    def reset(self):
        self.__init__()

    def snapshot(self):
        cards = {
            "debit": self.debit,
            "credit": self.credit,
        }
        return {
            "user": f"{self.customer.first_name} {self.customer.last_name}",
            "balance": self.domain.get_balance(self.account.account_id) / 100,
            "currency": self.account.currency,
            "atm_limit": self.atm_limit,
            "cards": {key: {"name": f"Karta {key}", "last4": card.last_four_digits, "status": card.status.value} for key, card in cards.items()},
            "transactions": [
                {"title": tx.description, "amount": tx.amount / 100, "date": date.today().isoformat()}
                for tx in reversed(self.domain.get_transactions(self.account.account_id)[-10:])
            ],
            "bills": [bill.get_details() for bill in self.domain.get_customer_bills(self.customer.customer_id)],
            "last_action": self.last_action,
            "pending": self.pending["summary"] if self.pending else None,
        }

    def propose(self, operation):
        self.pending = dict(operation)
        return self.pending

    def cancel(self):
        self.pending = None

    def confirm(self):
        if self.pending is None:
            raise ValueError("Brak operacji oczekującej na potwierdzenie.")
        op = self.pending
        kind = op["intent"]
        if kind == "block_card":
            self.domain.block_card(op["card_id"])
            result = "Karta została zablokowana."
        elif kind == "unblock_card":
            self.domain.unblock_card(op["card_id"])
            result = "Karta została odblokowana."
        elif kind == "change_atm_limit":
            self.atm_limit = op["new_limit_pln"]
            result = f"Nowy limit wynosi {self.atm_limit} złotych."
        elif kind == "pay_bill":
            self.domain.pay_bill(self.account.account_id, op["bill_id"])
            result = f"Opłacono rachunek {op['bill']}. Nowe saldo wynosi {self.account.balance / 100:.2f} złotych."
        elif kind == "pay_all_bills":
            self.domain.pay_all_bills(self.account.account_id, self.customer.customer_id)
            result = f"Opłacono wszystkie rachunki ({op['bills_label']}). Nowe saldo wynosi {self.account.balance / 100:.2f} złotych."
        else:
            raise ValueError(f"Nieobsługiwana operacja: {kind}")
        self.pending = None
        self.last_action = result
        return {"status": "executed", "op": kind, "message": result}

    def card_id(self, key):
        return self.debit.card_id if key == "debit" else self.credit.card_id

    def bill_match(self, name):
        bills = self.domain.get_unpaid_bills(self.customer.customer_id)
        if name:
            matches = [bill for bill in bills if name.lower() in bill.recipient.lower()]
            return matches[0] if len(matches) == 1 else None
        return bills[0] if len(bills) == 1 else None
