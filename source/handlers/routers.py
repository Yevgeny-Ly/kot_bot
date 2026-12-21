from aiogram import Router

from handlers.cart import router as cart_router
from handlers.catalog import router as catalog_router
from handlers.menu import router as menu_router
from handlers.orders import router as orders_router
from handlers.registration import router as registration_router


router = Router()
router.include_routers(
    registration_router,
    catalog_router,
    cart_router,
    orders_router,
    menu_router,
)
