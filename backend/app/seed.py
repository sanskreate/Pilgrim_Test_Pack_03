"""First-start data: products, one demo user per role, and optionally the sample artworks."""
from sqlalchemy import select

from . import workflow
from .auth import hash_password
from .checker import master
from .config import settings
from .db import transaction
from .models import ROLE_NAMES, Artwork, Product, User

NAMES = {"designer": "Dev Designer", "design_lead": "Leela Lead", "brand_manager": "Bina Brand",
         "regulatory": "Ravi Regulatory", "quality": "Queenie Quality", "print_vendor": "Parth Printer"}


def sample_files(products):
    """(code, product code, path) for A01-A12. A02_v2 is a revision, so it is left out."""
    by_name = {p.name.replace("%", "pct").replace(" ", "_"): p.code for p in products}
    for f in sorted((settings.data_dir / "artworks").glob("A[0-9][0-9]_*.png")):
        code, name = f.stem.split("_", 1)
        if name in by_name:
            yield code, by_name[name], f


def run() -> None:
    items = master.load(settings.data_dir / "product_master.csv")
    with transaction() as db:
        for p in items:
            db.merge(Product(code=p.code, name=p.name, variant=p.variant, net_quantity=p.net_quantity, mrp=p.mrp,
                             ingredients=p.ingredients, approved_claims=p.approved_claims))
        if settings.demo_password and not db.scalar(select(User.id).limit(1)):
            for role in ROLE_NAMES:
                db.add(User(email=f"{role.replace('_', '.')}@example.com", name=NAMES[role], role=role,
                            password_hash=hash_password(settings.demo_password)))
        db.flush()
        designer = db.scalar(select(User).where(User.role == "designer"))
        if settings.seed_samples and designer and not db.scalar(select(Artwork.id).limit(1)):
            for code, product_code, f in sample_files(items):
                art = Artwork(code=code, product_code=product_code)
                db.add(art)
                db.flush()
                workflow.add_version(db, art, designer, f.read_bytes(), "image/png", f.name, "Sample artwork")
