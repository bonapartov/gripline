from database import Base
from sqlalchemy import JSON
from sqlalchemy import Column
from sqlalchemy import Integer
from sqlalchemy import String


class Driver(Base):
    __tablename__ = "website_driver"

    id = Column(Integer, primary_key=True)
    first_name = Column(String)
    last_name = Column(String)
    slug = Column(String)
    city = Column(String, nullable=True)
    rating_by_class = Column(JSON, nullable=True)
