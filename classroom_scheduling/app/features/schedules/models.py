from datetime import datetime
from sqlalchemy import Boolean, Column, Date, DateTime, Enum, ForeignKey, Integer, String, Text, Time
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.features.users.models import RequestStatus


class Classroom(Base):
    __tablename__ = "classrooms"

    id = Column(Integer, primary_key=True, index=True)
    room_name = Column(String(50), unique=True, nullable=False, index=True)
    capacity = Column(Integer, nullable=False, default=40)
    location = Column(String(150), nullable=True, default="")

    reservations = relationship("Reservation", back_populates="classroom", cascade="all, delete-orphan")

    @property
    def room_code(self) -> str:
        return self.room_name


class Reservation(Base):
    __tablename__ = "reservations"

    id = Column(Integer, primary_key=True, index=True)
    classroom_id = Column(Integer, ForeignKey("classrooms.id"), nullable=False, index=True)
    instructor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    reservation_date = Column(Date, nullable=False, index=True)
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    subject_code = Column(String(50), nullable=False)
    purpose = Column(String(255), nullable=False)
    status = Column(Enum(RequestStatus), default=RequestStatus.PENDING, nullable=False, index=True)
    is_evsu_official = Column(Boolean, default=False, nullable=False, index=True)
    semester_label = Column(String(64), nullable=True)
    rejection_reason = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    decided_at = Column(DateTime, nullable=True)

    classroom = relationship("Classroom", back_populates="reservations")
    instructor = relationship("User", back_populates="reservations")


class SupportMessage(Base):
    __tablename__ = "support_messages"

    id = Column(Integer, primary_key=True, index=True)
    thread_token = Column(String(64), index=True, nullable=False)
    sender_name = Column(String(120), nullable=False)
    sender_role = Column(String(32), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    message = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)