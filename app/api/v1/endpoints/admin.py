from datetime import datetime, date
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from decimal import Decimal
from typing import Optional

from app.db.database import get_db
from app.models.models import (User, UserRole, ShopStatus, Transaction, TxType, TxStatus,
                                SellerBalance, PackageRequest, Subscription, PackageName,
                                Order, Notification, NotificationType)
from app.core.deps import admin_only
from app.core.response import ok, err

router = APIRouter(prefix="/admin", tags=["Admin"])


def seller_dict(u: User) -> dict:
    return {
        "id": u.id, "name": u.name, "email": u.email,
        "shopName": u.shop_name, "shopStatus": u.shop_status.value if u.shop_status else None,
        "createdAt": u.created_at.isoformat(),
        "isActive": u.is_active,
    }


def tx_dict_admin(t: Transaction) -> dict:
    return {
        "id": t.id, "type": t.type.value,
        "amount": float(t.amount), "status": t.status.value,
        "date": t.created_at.strftime("%Y-%m-%d"),
        "method": t.method,
        "sellerEmail": t.seller.email if t.seller else None,
        "txHash": t.tx_hash,
        "walletAddress": t.wallet_address,
    }


# ── Dashboard ──────────────────────────────────────

@router.get("/dashboard/stats")
async def dashboard_stats(admin: User = Depends(admin_only), db: AsyncSession = Depends(get_db)):
    total_sellers = (await db.execute(
        select(func.count(User.id)).where(User.role == UserRole.seller)
    )).scalar()
    pending_sellers = (await db.execute(
        select(func.count(User.id)).where(User.role == UserRole.seller, User.shop_status == ShopStatus.pending)
    )).scalar()
    pending_deposits = (await db.execute(
        select(func.count(Transaction.id)).where(
            Transaction.type == TxType.Deposit, Transaction.status == TxStatus.Pending)
    )).scalar()
    pending_withdrawals = (await db.execute(
        select(func.count(Transaction.id)).where(
            Transaction.type == TxType.Withdrawal, Transaction.status == TxStatus.Pending)
    )).scalar()
    total_products = (await db.execute(
        select(func.count()).select_from(__import__('app.models.models', fromlist=['Product']).Product)
    )).scalar()
    today_start = datetime.combine(date.today(), datetime.min.time())
    orders_today = (await db.execute(
        select(func.count(Order.id)).where(Order.created_at >= today_start)
    )).scalar()
    revenue = (await db.execute(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.type == TxType.Deposit, Transaction.status == TxStatus.Approved)
    )).scalar()

    return ok({
        "revenue": float(revenue),
        "products": total_products,
        "orders": orders_today,
        "pendingApprovals": pending_sellers,
        "totalSellers": total_sellers,
        "pendingDeposits": pending_deposits,
        "pendingWithdrawals": pending_withdrawals,
    })


# ── Seller Approvals ───────────────────────────────

@router.get("/sellers/pending")
async def pending_sellers(admin: User = Depends(admin_only), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(User).where(User.role == UserRole.seller, User.shop_status == ShopStatus.pending)
        .order_by(User.created_at.desc())
    )
    sellers = result.scalars().all()
    return ok({"shops": [seller_dict(s) for s in sellers]})


@router.get("/sellers")
async def all_sellers(admin: User = Depends(admin_only), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(User).where(User.role == UserRole.seller).order_by(User.created_at.desc())
    )
    return ok({"sellers": [seller_dict(s) for s in result.scalars().all()]})


@router.put("/sellers/{seller_id}/approve")
async def approve_seller(seller_id: int, admin: User = Depends(admin_only),
                         db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.id == seller_id, User.role == UserRole.seller))
    seller = result.scalar_one_or_none()
    if not seller:
        return err("Seller not found", 404)
    seller.shop_status = ShopStatus.approved
    db.add(seller)
    # Notify seller
    db.add(Notification(user_id=seller.id, title="Shop Approved!",
                        message="Your shop has been approved. You can now start selling.",
                        type=NotificationType.info))
    await db.commit()
    return ok({"shop": seller_dict(seller)})


@router.put("/sellers/{seller_id}/reject")
async def reject_seller(seller_id: int, admin: User = Depends(admin_only),
                        db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.id == seller_id, User.role == UserRole.seller))
    seller = result.scalar_one_or_none()
    if not seller:
        return err("Seller not found", 404)
    seller.shop_status = ShopStatus.rejected
    db.add(seller)
    db.add(Notification(user_id=seller.id, title="Shop Application Rejected",
                        message="Your shop application was not approved. Contact support for details.",
                        type=NotificationType.info))
    await db.commit()
    return ok({"success": True})


# ── Transactions (Deposits + Withdrawals combined) ─

@router.get("/transactions")
async def all_transactions(
    type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    admin: User = Depends(admin_only),
    db: AsyncSession = Depends(get_db),
):
    q = select(Transaction).options(selectinload(Transaction.seller))
    if type:
        q = q.where(Transaction.type == type)
    if status:
        q = q.where(Transaction.status == status)
    q = q.order_by(Transaction.created_at.desc())
    txns = (await db.execute(q)).scalars().all()
    return ok({"transactions": [tx_dict_admin(t) for t in txns]})


@router.put("/transactions/{tx_id}/approve")
async def approve_transaction(tx_id: str, admin: User = Depends(admin_only),
                              db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Transaction).options(selectinload(Transaction.seller)).where(Transaction.id == tx_id)
    )
    tx = result.scalar_one_or_none()
    if not tx:
        return err("Transaction not found", 404)
    if tx.status != TxStatus.Pending:
        return err("Transaction already processed", 400)

    tx.status = TxStatus.Approved
    db.add(tx)

    # Update balance
    bal_result = await db.execute(select(SellerBalance).where(SellerBalance.seller_id == tx.seller_id))
    bal = bal_result.scalar_one_or_none()
    if not bal:
        bal = SellerBalance(seller_id=tx.seller_id)

    if tx.type == TxType.Deposit:
        bal.balance += tx.amount
        bal.withdrawable += tx.amount
        bal.pending_deposit = max(Decimal("0"), bal.pending_deposit - tx.amount)
        notif_msg = f"Deposit of ${float(tx.amount):.2f} approved. Balance updated."
    else:
        bal.total_withdrawn += tx.amount
        notif_msg = f"Withdrawal of ${float(tx.amount):.2f} approved. Funds sent."

    db.add(bal)
    db.add(Notification(user_id=tx.seller_id, title="Transaction Approved",
                        message=notif_msg, type=NotificationType.wallet))
    await db.commit()
    await db.refresh(tx)
    return ok({"transaction": tx_dict_admin(tx)})


@router.put("/transactions/{tx_id}/reject")
async def reject_transaction(tx_id: str, admin: User = Depends(admin_only),
                             db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Transaction).options(selectinload(Transaction.seller)).where(Transaction.id == tx_id)
    )
    tx = result.scalar_one_or_none()
    if not tx:
        return err("Transaction not found", 404)
    if tx.status != TxStatus.Pending:
        return err("Already processed", 400)

    tx.status = TxStatus.Rejected
    db.add(tx)

    bal_result = await db.execute(select(SellerBalance).where(SellerBalance.seller_id == tx.seller_id))
    bal = bal_result.scalar_one_or_none()
    if bal:
        if tx.type == TxType.Deposit:
            bal.pending_deposit = max(Decimal("0"), bal.pending_deposit - tx.amount)
        else:
            # Refund the reserved amount
            bal.withdrawable += tx.amount
        db.add(bal)

    db.add(Notification(user_id=tx.seller_id, title="Transaction Rejected",
                        message=f"Your {tx.type.value.lower()} request of ${float(tx.amount):.2f} was rejected.",
                        type=NotificationType.wallet))
    await db.commit()
    await db.refresh(tx)
    return ok({"transaction": tx_dict_admin(tx)})


# ── Package Requests ───────────────────────────────

def pkg_req_dict(r: PackageRequest) -> dict:
    return {
        "id": r.id,
        "sellerEmail": r.seller.email if r.seller else None,
        "packageName": r.package_name,
        "price": float(r.price) if r.price else None,
        "status": r.status.value,
        "walletAddress": r.wallet_address,
        "txHash": r.tx_hash,
        "date": r.created_at.strftime("%Y-%m-%d"),
    }


@router.get("/requests")
async def all_package_requests(admin: User = Depends(admin_only), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(PackageRequest).options(selectinload(PackageRequest.seller))
        .order_by(PackageRequest.created_at.desc())
    )
    return ok({"requests": [pkg_req_dict(r) for r in result.scalars().all()]})


@router.put("/requests/{req_id}/approve")
async def approve_package(req_id: str, admin: User = Depends(admin_only),
                          db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(PackageRequest).options(selectinload(PackageRequest.seller)).where(PackageRequest.id == req_id)
    )
    req = result.scalar_one_or_none()
    if not req:
        return err("Request not found", 404)
    req.status = TxStatus.Approved
    db.add(req)

    # Update subscription
    sub_result = await db.execute(select(Subscription).where(Subscription.seller_id == req.seller_id))
    sub = sub_result.scalar_one_or_none()
    if sub:
        sub.package_name = PackageName(req.package_name)
    else:
        sub = Subscription(seller_id=req.seller_id, package_name=PackageName(req.package_name))
    db.add(sub)

    db.add(Notification(user_id=req.seller_id, title="Package Upgrade Approved!",
                        message=f"Your {req.package_name} package is now active.",
                        type=NotificationType.package))
    await db.commit()
    return ok({"request": pkg_req_dict(req)})


@router.put("/requests/{req_id}/reject")
async def reject_package(req_id: str, admin: User = Depends(admin_only),
                         db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(PackageRequest).options(selectinload(PackageRequest.seller)).where(PackageRequest.id == req_id)
    )
    req = result.scalar_one_or_none()
    if not req:
        return err("Request not found", 404)
    req.status = TxStatus.Rejected
    db.add(req)
    db.add(Notification(user_id=req.seller_id, title="Package Request Rejected",
                        message=f"Your {req.package_name} upgrade request was rejected.",
                        type=NotificationType.package))
    await db.commit()
    return ok({"request": pkg_req_dict(req)})


@router.put("/seller/{seller_id}/freeze")
async def freeze_package(seller_id: int, admin: User = Depends(admin_only),
                         db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Subscription).where(Subscription.seller_id == seller_id))
    sub = result.scalar_one_or_none()
    if sub:
        from app.models.models import PackageStatus
        sub.status = PackageStatus.Frozen
        db.add(sub)
        await db.commit()
    return ok({"success": True})


@router.put("/seller/{seller_id}/unfreeze")
async def unfreeze_package(seller_id: int, admin: User = Depends(admin_only),
                           db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Subscription).where(Subscription.seller_id == seller_id))
    sub = result.scalar_one_or_none()
    if sub:
        from app.models.models import PackageStatus
        sub.status = PackageStatus.Active
        db.add(sub)
        await db.commit()
    return ok({"success": True})
