"""Symulowany system bankowy (fikcyjny klient, bez prawdziwych danych).

To jedyne źródło prawdy o stanie. Asystent może mówić tylko to, co wynika z wyników
zwracanych przez tę klasę. Operacje zmieniające stan są dwufazowe:

    propose() -> PENDING  ->  confirm() -> EXECUTED | FAILED
                          ->  cancel()  -> CANCELLED

Przed confirm() stan banku się nie zmienia. Po EXECUTED cancel() jest odrzucane
(BankError "already_executed"), a cofnięcie to osobna operacja (UNDO_KIND).
"""
