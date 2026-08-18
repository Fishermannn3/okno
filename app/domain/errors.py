"""Ошибки предметной области. Каждая знает, что показать человеку."""


class DomainError(Exception):
    code = "DOMAIN_ERROR"
    message = "Что-то пошло не так"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message


class SlotTaken(DomainError):
    code = "SLOT_TAKEN"
    message = "Это время только что заняли"


class OutOfHours(DomainError):
    code = "OUT_OF_HOURS"
    message = "В это время мастер не работает"


class TooLate(DomainError):
    code = "TOO_LATE"
    message = "Так близко записаться уже нельзя"


class ServiceInactive(DomainError):
    code = "SERVICE_INACTIVE"
    message = "Услуга больше не доступна"


class BookingLimit(DomainError):
    code = "BOOKING_LIMIT"
    message = "У вас уже есть три будущие записи"


class NotFound(DomainError):
    code = "NOT_FOUND"
    message = "Не найдено"
