from aiogram import F, Router
from aiogram.types import Message

from services.chat_screens import send_screen, delete_user_message


router = Router()


@router.message(F.text == "Правила и условия")
async def terms_and_conditions(message: Message):
    text = (
        "Можем принимать оплату в USDT 💸 \nКурс и условия согласовываем на момент расчёта."
        "\n🚨Уважаемые клиенты, перед активацией устройств осматривайте их на наличие дефектов."
        "Активированные устройства обмену или возврату подлежат в следующих случаях:"
        "\n- устройство не включается (не актив)"
        "\n- не активируется, заблокирован оператором"
        "\n- проблема с экраном (не актив или после активации проблема обнаружена в день активации)"
        "\n- проблема с камерой(проблема обнаружена в день активации)"
        "\n- нет сети (не видит SIM)"
        "\n- проблема с динамиком (проблема обнаружена в день активации)"
        "\n- проблема с боковыми кнопками (проблема обнаружена в день активации)"
        "\nГарантия действует в течении установленных сроков обслуживания - 7 дней с момента отгрузки."
    )
    await send_screen(message, text)


@router.message()
async def delete_unhandled_message(message: Message):
    await delete_user_message(message)
