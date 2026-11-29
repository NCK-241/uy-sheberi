from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Category, RepairEvent, RepairLine, RepairRequest, Service, User, utc_now
from .reviews import ReviewCreate, create_review, get_review
from .security import hash_password

CATALOG = (
    ("kir-zhugu", "Кір жуғыш машина", "Су ағызу, айналдыру және іске қосылу ақаулары.", "washer", (
        ("Кір жуғыш машинаны диагностикалау", "Қуат, барабан, су беру және ағызу жүйелерін тексеру.", 3500),
        ("Су ағызу жүйесін жөндеу", "Сүзгіні, сорғыны және ағызу түтігін тексеріп, ақаулы бөлікті жөндеу.", 7000),
        ("Барабанның айналу ақауын жөндеу", "Жетек пен мойынтіректерді тексеріп, айналу кезіндегі шудың себебін анықтау.", 12000),
    )),
    ("tonazytkysh", "Тоңазытқыш", "Салқындату, мұз қату және артық шу мәселелері.", "fridge", (
        ("Тоңазытқышты диагностикалау", "Камера температурасын, есік тығыздағышын және салқындату жүйесін тексеру.", 4500),
        ("Салқындату жүйесін жөндеу", "Салқындату әлсіреген немесе камерада біркелкі болмаған кездегі тексеру және жөндеу.", 14000),
        ("Есік тығыздағышын ауыстыру", "Тығыздағыштың өлшемін анықтау, ауыстыру және есіктің дұрыс жабылуын тексеру.", 9000),
    )),
    ("ydys-zhuu", "Ыдыс жуғыш машина", "Су жинау, жуу және кептіру ақаулары.", "dishwasher", (
        ("Ыдыс жуғыш машинаны диагностикалау", "Су айналымын, басқаруды, сүзгіні және бағдарламалардың орындалуын тексеру.", 4000),
        ("Су беру мен ағызуды жөндеу", "Су деңгейі, клапан, сүзгі және ағызу сорғысының ақауын анықтау.", 8000),
    )),
    ("pesh", "Пеш және пісіру панелі", "Электр пешінің қыздыру және басқару ақаулары.", "oven", (
        ("Электр пешін диагностикалау", "Температураны реттеу, қыздыру және басқару түйіндерін тексеру.", 4500),
        ("Қыздыру элементін ауыстыру", "Ақаулы элементті анықтау, үйлесімді бөлшекті таңдау және қызуды тексеру.", 10500),
    )),
    ("konditsioner", "Кондиционер", "Салқындату, ауа ағыны және су ағызу мәселелері.", "ac", (
        ("Кондиционерді диагностикалау", "Ішкі және сыртқы блоктардың негізгі жұмыс параметрлерін тексеру.", 6000),
        ("Ішкі блокты тазалау", "Сүзгілерді, жылу алмастырғышты және конденсат кететін арнаны тазалау.", 9500),
        ("Су ағызу түтігін қалпына келтіру", "Су ағуының себебін тауып, конденсаттың дұрыс кетуін қалпына келтіру.", 8500),
    )),
    ("shagyn-tehnika", "Шағын тұрмыстық техника", "Шаңсорғыш пен микротолқынды пеш ақаулары.", "plug", (
        ("Шаңсорғышты диагностикалау", "Тарту күшінің төмендеу себебін, қуат сымын және сүзгілерді тексеру.", 3000),
        ("Микротолқынды пешті диагностикалау", "Жылыту, айналмалы табақ және басқару ақауларын анықтау.", 3500),
    )),
)

DEMO_ACCOUNTS = (
    ("Демо клиент", "client@uy-sheberi.example", "+77010000001", "client"),
    ("Айдана Төлеген", "master@uy-sheberi.example", "+77010000002", "master"),
    ("Демо әкімші", "admin@uy-sheberi.example", "+77010000003", "admin"),
    ("Данияр Сейіт", "master2@uy-sheberi.example", "+77010000004", "master"),
    ("Әлихан Нұртаев", "master3@uy-sheberi.example", "+77010000005", "master"),
)
DEMO_PASSWORD = "UySheberi-Demo47"

DEMO_REVIEWS = (
    ("US-47000002", "master", 7, "Аружан", 5, "Ыдыс жуғыш машинаның сүзгісін тексеріп, судың неге қалатынын түсіндірді. Қазір бағдарлама толық аяқталады."),
    ("US-47000003", "master", 1, "Нұрлан", 5, "Кір жуғыш машинаны уақытында алып келдім. Шебер сорғыны тексеріп, бағаны алдын ала айтты."),
    ("US-47000004", "master2", 4, "Әсел", 5, "Тоңазытқыш қайта салқындата бастады. Есікті қалай дұрыс реттеу керегін де көрсетті."),
    ("US-47000005", "master2", 6, "Марат", 4, "Есік тығыздағышын ауыстырды. Бөлшек бір күн кешігіп келді, жөндеудің сапасына ризамын."),
    ("US-47000006", "master3", 10, "Мөлдір", 4, "Пештің қызуы түзелді. Жұмыс біткенін сайттан қарап, дайын болғанда алып кеттім."),
    ("US-47000007", "master3", 12, "Арман", 5, "Кондиционер тазартылғаннан кейін тыныш жұмыс істей бастады. Қандай күтім керек екенін түсіндірді."),
)


def seed_catalog(db: Session) -> None:
    if db.scalar(select(Category.id).limit(1)):
        return
    for slug, name, description, icon, services in CATALOG:
        category = Category(slug=slug, name=name, description=description, icon=icon)
        category.services = [
            Service(name=title, description=details, price_from=price)
            for title, details, price in services
        ]
        db.add(category)
    db.commit()


def seed_demo(db: Session) -> None:
    people: dict[str, User] = {}
    for full_name, email, phone, role in DEMO_ACCOUNTS:
        person = db.scalar(select(User).where(User.email == email))
        if person is None:
            person = User(
                full_name=full_name, email=email, phone=phone,
                password_hash=hash_password(DEMO_PASSWORD), role=role,
            )
            db.add(person)
        elif email == "master@uy-sheberi.example" and person.full_name == "Демо шебер":
            person.full_name = full_name
        people[email.split("@", 1)[0]] = person
    db.flush()
    sample_service = db.scalar(select(Service).order_by(Service.id).limit(1))
    if sample_service and not db.scalar(select(RepairRequest.id).where(RepairRequest.code == "US-47000001")):
        client = people["client"]
        master = people["master"]
        admin = people["admin"]
        repair = RepairRequest(
            code="US-47000001", user_id=client.id, master_id=master.id,
            contact_name=client.full_name, phone=client.phone, brand="Samsung", model="WW70",
            description="Жуу аяқталған кезде су барабан ішінде қалып қояды.",
            method="workshop", address="", status="in_progress", price_estimate=8500,
            items=[RepairLine(
                service_id=sample_service.id, service_name=sample_service.name,
                quantity=1, unit_price=sample_service.price_from,
            )],
            events=[
                RepairEvent(status="new", actor_id=client.id, note="Өтінім жіберілді."),
                RepairEvent(status="accepted", actor_id=admin.id, note="Өтінім қабылданып, шебер тағайындалды."),
                RepairEvent(status="in_progress", actor_id=master.id, note="Су ағызу жүйесі тексеріліп жатыр."),
            ],
        )
        db.add(repair)
    db.commit()
    if sample_service:
        seed_demo_reviews(db, people, sample_service)


def seed_demo_reviews(db: Session, people: dict[str, User], sample_service: Service) -> None:
    for code, master_key, service_id, contact, stars, comment in DEMO_REVIEWS:
        repair = add_demo_repair(
            db, people[master_key], db.get(Service, service_id) or sample_service,
            code=code, contact_name=contact, phone=f"+770100000{int(code[-1]) + 10:02d}",
            age_days=12 - int(code[-1]),
        )
        if repair and not get_review(db, repair.id):
            create_review(db, repair, ReviewCreate(stars=stars, comment=comment), verified_guest=True)

    client = people["client"]
    add_demo_repair(
        db, people["master2"], db.get(Service, 4) or sample_service,
        code="US-47000008", contact_name="Демо клиент", phone=client.phone, client=client,
        age_days=1, completed=False,
    )
    add_demo_repair(
        db, people["master"], db.get(Service, 7) or sample_service,
        code="US-47000009", contact_name=client.full_name, phone=client.phone, client=client, age_days=3,
    )
    add_demo_repair(
        db, people["master3"], db.get(Service, 12) or sample_service,
        code="US-4700000A", contact_name="Демо қонақ", phone="+77010000020", age_days=2,
    )


def add_demo_repair(
    db: Session,
    master: User,
    service: Service,
    *,
    code: str,
    contact_name: str,
    phone: str,
    age_days: int,
    client: User | None = None,
    completed: bool = True,
) -> RepairRequest | None:
    existing = db.scalar(select(RepairRequest).where(RepairRequest.code == code))
    if existing:
        return existing if existing.contact_name == contact_name and existing.phone == phone else None
    opened = utc_now() - timedelta(days=age_days)
    events = [
        RepairEvent(status="new", note="Өтінім жіберілді.", created_at=opened),
        RepairEvent(status="accepted", note="Шебер тағайындалды.", created_at=opened + timedelta(hours=1)),
    ]
    if completed:
        events.extend([
            RepairEvent(status="in_progress", note="Диагностика жүргізілді.", created_at=opened + timedelta(hours=2)),
            RepairEvent(status="ready", note="Техника жөнделіп, тексерілді.", created_at=opened + timedelta(hours=4)),
            RepairEvent(status="completed", note="Техника клиентке берілді.", created_at=opened + timedelta(hours=5)),
        ])
    repair = RepairRequest(
        code=code, user_id=client.id if client else None, master_id=master.id,
        contact_name=contact_name, phone=phone, brand="LG", model="",
        description="Қызметті көрсетуге арналған демо өтінім.", method="workshop", address="",
        status="completed" if completed else "accepted",
        price_estimate=service.price_from if completed else None, created_at=opened,
        items=[RepairLine(
            service_id=service.id, service_name=service.name, quantity=1, unit_price=service.price_from,
        )],
        events=events,
    )
    db.add(repair)
    db.commit()
    return repair
