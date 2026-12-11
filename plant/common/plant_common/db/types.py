"""공용 컬럼 타입. SQL Server와 SQLite 양쪽에서 `create_all`이 되도록 방언 전용 타입을 쓰지 않는다.

| 설계서 형식 | 여기 이름 | SQL Server | 비고 |
|---|---|---|---|
| 수량 소수 5자리 | `Qty` | decimal(19,5) | ERP 개요 4.7절 |
| 단가·외화·환율 소수 4자리 | `Price` | decimal(19,4) | |
| %·진척률 소수 2자리 | `Rate` | decimal(9,2) | |
| 원화 금액 | `Amount` | bigint | 정수 |
| 코드값 `char(7)` | `Code` | char(7) | 사용자정의코드 소분류 |
| 연월 `YYYYMM` | `YearMonth` | char(6) | |
| `int identity`(기록 테이블 `bigint`) | `BigId` | bigint | SQLite에서는 rowid 자동 증가가 되도록 integer |
| nvarchar(n) / nvarchar(max) | `NStr(n)` / `NText` | | |
| varchar(n) | `Str(n)` | nvarchar(n) | pymssql은 varchar에 든 한글(cp949)을 깨뜨려 읽으므로 SQL Server에서는 nvarchar로 만든다. SQLite는 그대로 |
| bit | `Bit` | bit | |
| datetime2(0) | `DT` | datetime2 | 한국 표준시, 시간대 없음 |
| datetime2(3) | `DT3` | datetime2(3) | 밀리초까지 남기는 기록 칸 |
| varbinary(n) | `Bin(n)` | varbinary(n) | |
"""

from sqlalchemy.dialects import mssql
from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Time,
    Unicode,
    UnicodeText,
)

Qty = Numeric(19, 5)
Price = Numeric(19, 4)
Rate = Numeric(9, 2)
Amount = BigInteger()
Code = CHAR(7)
YearMonth = CHAR(6)
BigId = BigInteger().with_variant(Integer(), "sqlite")
Bit = Boolean()
# SQL Server에서는 datetime2(0)(초 단위), nvarchar(max). 모델은 이 이름만 쓰고 방언 타입을 직접 쓰지 않는다.
DT = DateTime().with_variant(mssql.DATETIME2(0), "mssql")
# datetime2(3): 밀리초까지 남기는 기록 칸(PMS 감사 기록·연동 기록의 일시). 시스템 설계서가 3을 적은 칸에만 쓴다.
DT3 = DateTime().with_variant(mssql.DATETIME2(3), "mssql")
D = Date().with_variant(mssql.DATE(), "mssql")
TimeOfDay = Time().with_variant(mssql.TIME(0), "mssql")
Int = Integer()
SmallInt = SmallInteger()
NText = UnicodeText().with_variant(mssql.NVARCHAR("max"), "mssql")


def NStr(n: int) -> Unicode:
    return Unicode(n)


def Str(n: int) -> String:
    # SQL Server: pymssql로는 varchar의 한글이 깨져 읽힌다(Korean_Wansung 칸을 latin-1로 풂). 짧은 한글 값(구분·상태)이
    # 든 칸이 많아 Str 전체를 nvarchar로 만든다.
    return String(n).with_variant(mssql.NVARCHAR(n), "mssql")


def Char(n: int) -> CHAR:
    return CHAR(n)


def Bin(n: int) -> LargeBinary:
    return LargeBinary(n)


__all__ = [
    "Qty", "Price", "Rate", "Amount", "Code", "YearMonth", "BigId", "Bit", "DT", "D",
    "DT3", "TimeOfDay", "Int", "SmallInt", "NText", "NStr", "Str", "Char", "Bin",
]
