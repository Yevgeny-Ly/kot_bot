from aiogram import F, Router
from aiogram.types import Message

from services.chat_screens import send_screen, delete_user_message, get_reply_keyboard
from database.repositories.users import has_registered_phone


router = Router()


@router.message(F.text == "Правила и условия")
async def terms_and_conditions(message: Message):
    text = (
        "Можем принимать оплату в USDT 💸\n"
        "Курс и условия согласовываем на момент расчёта.\n\n"
        "🚨 Уважаемые клиенты, перед активацией устройств осматривайте их на наличие дефектов. "
        "Активированные устройства обмену или возврату подлежат в следующих случаях:\n\n"
        "- устройство не включается (не актив)\n"
        "- не активируется, заблокирован на оператора\n"
        "- проблема с экраном (не актив, актив — проблема обнаружена в день активации)\n"
        "- проблема с камерой (проблема обнаружена в день активации)\n"
        "- нет сети (не видит SIM)\n"
        "- проблема с динамиком (проблема обнаружена в день активации)\n"
        "- проблема с боковыми кнопками (проблема обнаружена в день активации)\n\n"
        "Гарантия действует в течении установленных сроков обслуживания — 7 дней с момента отгрузки.\n\n"
        "Вернуть устройство необходимо в день обращения, либо сроки согласовать с менеджером.\n"
        "📵 Возврат или обмен происходит после заключения СЦ\n"
        "📵 Активированные устройства с царапинами, не прокрасами и с любыми косметическими дефектами возврату не подлежат\n"
        "📵 Все устройства Apple должны быть отвязаны от iCloud\n"
        "📵 Уважаемые клиенты, мы не несём ответственности за неудачные модификации в телефоне, "
        "проведенные Вами(вашими клиентами), не принимаем их обратно — это не гарантийный случай, "
        "если вы сбросили Samsung до заводских настроек, в результате чего прошивка стала кривой, "
        "возврату устройство не подлежит"
    )
    await send_screen(message, text)


@router.message(F.text == "Контакты")
async def contacts(message: Message):
    text = (
        "Для заказа :\n"
        "+7 (978) 470-30-72 Дарья\n"
        "+7 (978) 336-84-40 Александр\n"
        "@x_K_O_T_x_zakaz"
    )
    await send_screen(message, text)


@router.message(F.text == "Доставка по городам")
async def delivery_by_city(message: Message):
    text = (
        "Режим работы курьерской доставки в праздничные дни:\n\n"
        "26.12 (суббота) — Евпатория\n"
        "27.12 (воскресенье) — Бахчисарай, Севастополь\n"
        "28.12 (понедельник) — Ялта, Алушта\n"
        "29.12 (вторник) — Феодосия, Судак, Белогорск\n"
        "30.12 (среда) — Севастополь, Бахчисарай\n"
        "31.12–03.01 — выходные дни"
    )
    await send_screen(message, text)


@router.message()
async def delete_unhandled_message(message: Message):
    if (message.chat.type == "private" and message.text and message.from_user
            and await has_registered_phone(message.from_user.id)):
        await send_screen(message, "Главное меню", get_reply_keyboard())
        return
    await delete_user_message(message)
