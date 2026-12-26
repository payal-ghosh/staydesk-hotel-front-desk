# Design

```mermaid
erDiagram
    ROOMS ||--o{ RESERVATIONS : "booked as"
    GUESTS ||--o{ RESERVATIONS : makes
    ROOMS ||--o{ SLOTS : "occupied by"
    RESERVATIONS ||--|| SLOTS : holds
    RESERVATIONS ||--o{ LEDGER : "paid through"
    LEDGER |o--o| LEDGER : reverses
    RESERVATIONS ||--o{ AUDIT : records
    ROOMS ||--o{ AUDIT : records
    USERS ||--o{ SESSIONS : opens
```

The schema is `src/staydesk/migrations/0001_initial.sql`. To change it, add the next numbered file; never edit one that has been applied. `python run.py migrate` applies pending files, each in its own transaction, and records them in `schema_migrations`. Copy the database file first: there are no down migrations.

## Booking states

| From | To | Who | Conditions |
|---|---|---|---|
| Confirmed | Checked in | Reception, manager | Arrival date, clean room, previous guest gone |
| Confirmed | Cancelled | Reception, manager | Nothing received; reason given |
| Confirmed | No-show | Reception, manager | The day after arrival or later; nothing received |
| Checked in | Checked out | Reception, manager | Departure date, zero balance |
| Checked in | Checked out (late) | Manager | After departure date, zero balance; reason given |

The last three states are final. Checkout marks the room dirty. A late checkout keeps the billed dates.

## Choices worth knowing

- Money is stored in whole paise.
- A booking keeps the room rate it was made at. Changing its dates or room uses the current rate, and staff must confirm the new total.
- A change that would cost less than the guest has paid is refused until a receipt is reversed.
- Each booking or receipt form carries a one-time key, so a repeated click cannot create a second record.
- Ledger and history rows cannot be updated or deleted; triggers refuse it.
- Releasing a block that has started keeps the past nights as out of service.
- Report figures for rooms cover completed nights. Receipts use the date they were recorded.
