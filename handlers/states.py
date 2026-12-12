from aiogram.fsm.state import State, StatesGroup


class AddClientStates(StatesGroup):
    waiting_inbound  = State()   # выбор инбаунда перед созданием
    waiting_email    = State()
    waiting_traffic  = State()
    waiting_devices  = State()
    waiting_expire_choice = State()
    waiting_group = State()
    waiting_confirm = State()
