import random, string
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.database import get_db
from app.models.models import Order, OrderItem, SellerProduct, User, OrderStatus, Notification, NotificationType
from app.core.deps import current_user, admin_only, seller_only
from app.core.response import ok, err

router = APIRouter(prefix="/orders", tags=["Orders"])


def gen_order_id():
    return "ORD-" + "".join(random.choices(string.digits, k=5))


def order_dict(o: Order) -> dict:
    return {
        "id": o.id,
        "items": [
            {
                "productId": oi.seller_product_id,
                "name": oi.product_name,
                "price": float(oi.price),
                "quantity": oi.quantity,
                "image": oi.image,
                "category": oi.category,
                "sellerId": oi.seller_id,
            }
            for oi in (o.items or [])
        ],
        "subtotal": float(o.subtotal),
        "tax": float(o.tax),
        "shipping": float(o.shipping),
        "total": float(o.total),
        "status": o.status.value,
        "shippingAddress": {
            "name": o.shipping_name,
            "address": o.shipping_address,
            "city": o.shipping_city,
            "zip": o.shipping_zip,
        },
        "paymentMethod": o.payment_method,
        "createdAt": o.created_at.isoformat(),
    }


class OrderItemIn(BaseModel):
    productId: int
    name: str
    price: float
    quantity: int
    image: Optional[str] = None
    category: Optional[str] = None
    sellerEmail: Optional[str] = None


class ShippingAddress(BaseModel):
    name: str
    address: str
    city: str
    zip: str
    email: Optional[str] = None


class OrderIn(BaseModel):
    items: list[OrderItemIn]
    shippingAddress: ShippingAddress
    paymentMethod: str = "card"


class StatusUpdate(BaseModel):
    status: str


@router.post("")
async def create_order(data: OrderIn, user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)):
    subtotal = sum(i.price * i.quantity for i in data.items)
    tax = round(subtotal * 0.08, 2)
    total = subtotal + tax
    order_id = gen_order_id()

    order = Order(
        id=order_id,
        customer_id=user.id,
        subtotal=subtotal, tax=tax, shipping=0, total=total,
        shipping_name=data.shippingAddress.name,
        shipping_address=data.shippingAddress.address,
        shipping_city=data.shippingAddress.city,
        shipping_zip=data.shippingAddress.zip,
        payment_method=data.paymentMethod,
    )
    db.add(order)
    await db.flush()

    # Collect unique seller IDs for notifications
    seller_ids = set()
    for item in data.items:
        oi = OrderItem(
            order_id=order_id,
            seller_product_id=item.productId,
            product_name=item.name,
            price=item.price,
            quantity=item.quantity,
            image=item.image,
            category=item.category,
        )
        # Try to find seller
        if item.productId:
            sp_result = await db.execute(select(SellerProduct).where(SellerProduct.id == item.productId))
            sp = sp_result.scalar_one_or_none()
            if sp:
                oi.seller_id = sp.seller_id
                seller_ids.add(sp.seller_id)
                sp.sales += item.quantity
                db.add(sp)
        db.add(oi)

    # Notify sellers
    for sid in seller_ids:
        db.add(Notification(
            user_id=sid, title="New Order Received",
            message=f"Order {order_id} placed — ${total:.2f}",
            type=NotificationType.order,
        ))

    await db.commit()
    result = await db.execute(
        select(Order).options(selectinload(Order.items)).where(Order.id == order_id)
    )
    return ok({"order": order_dict(result.scalar_one()), "orderId": order_id}, 201)


@router.get("")
async def my_orders(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Customer's orders OR seller's orders depending on role."""
    q = select(Order).options(selectinload(Order.items))
    if user.role.value == "customer":
        q = q.where(Order.customer_id == user.id)
    elif user.role.value == "seller":
        # Orders containing seller's products
        q = q.join(OrderItem, Order.id == OrderItem.order_id)\
              .where(OrderItem.seller_id == user.id).distinct()
    q = q.order_by(Order.created_at.desc())
    orders = (await db.execute(q)).scalars().all()
    return ok({"orders": [order_dict(o) for o in orders]})


@router.get("/seller")
async def seller_orders(user: User = Depends(seller_only), db: AsyncSession = Depends(get_db)):
    q = select(Order).options(selectinload(Order.items))\
        .join(OrderItem, Order.id == OrderItem.order_id)\
        .where(OrderItem.seller_id == user.id).distinct()\
        .order_by(Order.created_at.desc())
    orders = (await db.execute(q)).scalars().all()
    return ok({"orders": [order_dict(o) for o in orders]})


@router.get("/customer")
async def customer_orders(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    q = select(Order).options(selectinload(Order.items))\
        .where(Order.customer_id == user.id).order_by(Order.created_at.desc())
    orders = (await db.execute(q)).scalars().all()
    return ok({"orders": [order_dict(o) for o in orders]})


@router.get("/{order_id}")
async def get_order(order_id: str, user: User = Depends(current_user),
                    db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Order).options(selectinload(Order.items)).where(Order.id == order_id)
    )
    o = result.scalar_one_or_none()
    if not o:
        return err("Order not found", 404)
    return ok({"order": order_dict(o)})


@router.put("/{order_id}/status")
async def update_status(order_id: str, data: StatusUpdate,
                        user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Order).options(selectinload(Order.items)).where(Order.id == order_id)
    )
    o = result.scalar_one_or_none()
    if not o:
        return err("Order not found", 404)
    o.status = data.status
    o.updated_at = datetime.utcnow()
    db.add(o)
    await db.commit()
    await db.refresh(o)
    return ok({"order": order_dict(o)})
