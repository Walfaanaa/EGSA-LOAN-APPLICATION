from datetime import date, timedelta
from pathlib import Path
import re

import mysql.connector
import pandas as pd
import streamlit as st


# ============================================================
# PAGE CONFIGURATION
# ============================================================
st.set_page_config(
    page_title="EGSA2025 | Short-Term Loan Dashboard",
    page_icon="💰",
    layout="wide"
)

st.title("💰 EGSA2025 Short-Term Loan Management")


# ============================================================
# DATABASE CONFIGURATION
# ============================================================
DB_NAME = st.secrets["DB_NAME"]
DB_TABLE = st.secrets["DB_TABLE"]

DEFAULT_FROM_ACCOUNT = "1000724673337"

# Member achievement source.
# Change these settings if your actual member table/columns differ.
MEMBER_TABLE = st.secrets.get("MEMBER_TABLE", "egsa2026_plan")
MEMBER_ID_COLUMN = st.secrets.get("MEMBER_ID_COLUMN", "id")
MEMBER_ACHIEVEMENT_COLUMN = st.secrets.get(
    "MEMBER_ACHIEVEMENT_COLUMN",
    "End_2026_achievement"
)

STATUSES = [
    "In Progress",
    "completed",
    "Overdue",
    "Cancelled"
]


# ============================================================
# SHORT-TERM LOAN POLICY
# ============================================================
# capital = minimum member achievement/capital required.
# group = independent loan group.
# ============================================================
LOAN_LEVELS = {
    "level_1": {
        "amount": 5000,
        "rate": 5,
        "term": 15,
        "capital": 45000,
        "group": 1
    },
    "level_2": {
        "amount": 10000,
        "rate": 10,
        "term": 30,
        "capital": 45000,
        "group": 1
    },
    "level_3": {
        "amount": 15000,
        "rate": 15,
        "term": 45,
        "capital": 45000,
        "group": 1
    },
    "level_4": {
        "amount": 25000,
        "rate": 15,
        "term": 60,
        "capital": 45000,
        "group": 1
    },
    "level_5": {
        "amount": 50000,
        "rate": 15,
        "term": 90,
        "capital": 75000,
        "group": 2
    },
    "level_6": {
        "amount": 100000,
        "rate": 15,
        "term": 180,
        "capital": 125000,
        "group": 2
    },
    "level_7": {
        "amount": 150000,
        "rate": 15,
        "term": 270,
        "capital": 250000,
        "group": 2
    },
    "level_8": {
        "amount": 200000,
        "rate": 15,
        "term": 360,
        "capital": 300000,
        "group": 2
    }
}


# ============================================================
# SAFE DATABASE IDENTIFIERS
# ============================================================
def validate_identifier(value, name="database identifier"):
    """
    Prevent unsafe SQL identifiers.
    Allows ordinary table and column names.
    """

    value = str(value)

    if not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise ValueError(f"Invalid {name}: {value}")

    return f"`{value}`"


LOAN_TABLE_SQL = validate_identifier(DB_TABLE, "loan table")
MEMBER_TABLE_SQL = validate_identifier(MEMBER_TABLE, "member table")

MEMBER_ID_SQL = validate_identifier(
    MEMBER_ID_COLUMN,
    "member ID column"
)

MEMBER_ACHIEVEMENT_SQL = validate_identifier(
    MEMBER_ACHIEVEMENT_COLUMN,
    "member achievement column"
)


# ============================================================
# DATABASE CONNECTION
# ============================================================
def get_db_connection():

    connection_args = {
        "host": st.secrets["DB_HOST"],
        "port": int(st.secrets["DB_PORT"]),
        "user": st.secrets["DB_USER"],
        "password": st.secrets["DB_PASSWORD"],
        "database": DB_NAME,
        "connection_timeout": 30,
        "autocommit": False
    }

    ca_path = st.secrets.get("DB_SSL_CA")

    if ca_path:

        if not Path(ca_path).is_file():
            raise FileNotFoundError(
                f"CA certificate not found: {ca_path}"
            )

        connection_args.update({
            "ssl_ca": ca_path,
            "ssl_verify_cert": True,
            "ssl_verify_identity": True
        })

    return mysql.connector.connect(**connection_args)


# ============================================================
# DATABASE SCHEMA INFORMATION
# ============================================================
@st.cache_data(ttl=300)
def get_table_schema():

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    try:

        cursor.execute(
            """
            SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, EXTRA
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = %s
              AND TABLE_NAME = %s
            """,
            (DB_NAME, DB_TABLE)
        )

        rows = cursor.fetchall()

        schema = {
            row["COLUMN_NAME"].lower(): row
            for row in rows
        }

        required_columns = {
            "loan_id",
            "business_date",
            "id",
            "loan_type",
            "disbursed_amount",
            "interest_rate",
            "interest_amount",
            "collection_amount",
            "from_account",
            "to_account",
            "due_date",
            "phone_no",
            "status"
        }

        missing = required_columns - set(schema.keys())

        if missing:
            raise ValueError(
                "Missing loan-table columns: "
                + ", ".join(sorted(missing))
            )

        return schema

    finally:
        cursor.close()
        conn.close()


# ============================================================
# DATA TYPE CONVERSION
# ============================================================
def convert_value(column_name, value):

    schema = get_table_schema()
    column = schema[column_name.lower()]
    data_type = column["DATA_TYPE"].lower()

    if value is None:
        return None

    if data_type in [
        "int", "integer", "bigint", "smallint",
        "mediumint", "tinyint"
    ]:
        return int(value)

    if data_type in [
        "decimal", "numeric", "float", "double"
    ]:
        return float(value)

    if data_type == "date":
        return value

    return str(value)


def format_date_for_column(column_name, value):

    schema = get_table_schema()
    data_type = schema[column_name.lower()]["DATA_TYPE"].lower()

    if data_type in ["date", "datetime", "timestamp"]:
        return value

    return value.strftime("%m/%d/%Y")


# ============================================================
# GENERATE NEXT LOAN ID
# ============================================================
def get_next_loan_id(cursor):

    schema = get_table_schema()
    loan_id_column = schema["loan_id"]

    if "auto_increment" in str(
        loan_id_column["EXTRA"]
    ).lower():

        raise ValueError(
            "loan_id is AUTO_INCREMENT. "
            "Remove loan_id from the INSERT statement."
        )

    data_type = loan_id_column["DATA_TYPE"].lower()

    if data_type not in [
        "int", "integer", "bigint", "smallint",
        "mediumint", "tinyint"
    ]:
        raise ValueError(
            "loan_id must be numeric for sequential numbering."
        )

    cursor.execute(
        f"""
        SELECT COALESCE(MAX(`loan_id`), 0) + 1
        FROM {LOAN_TABLE_SQL}
        """
    )

    return int(cursor.fetchone()[0])


# ============================================================
# GET MEMBER ACHIEVEMENT
# ============================================================
def get_member_achievement(member_id):

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    try:

        query = f"""
            SELECT
                {MEMBER_ID_SQL} AS member_id,
                {MEMBER_ACHIEVEMENT_SQL} AS achievement
            FROM {MEMBER_TABLE_SQL}
            WHERE {MEMBER_ID_SQL} = %s
            LIMIT 1
        """

        cursor.execute(query, (member_id,))
        row = cursor.fetchone()

        if not row:
            return None

        achievement = row["achievement"]

        return float(achievement or 0)

    finally:
        cursor.close()
        conn.close()


# ============================================================
# GET LOAN GROUP
# ============================================================
def get_loan_group(loan_type):

    config = LOAN_LEVELS.get(str(loan_type).strip().lower())

    if not config:
        return None

    return config["group"]


# ============================================================
# CHECK PREVIOUS LOANS IN THE SAME GROUP
# ============================================================
def check_previous_loan(member_id, selected_loan_type):

    selected_group = get_loan_group(selected_loan_type)

    if selected_group is None:
        return {
            "allowed": False,
            "message": "Invalid loan level.",
            "previous_loans": []
        }

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    try:

        cursor.execute(
            f"""
            SELECT
                `loan_id`,
                `loan_type`,
                `status`,
                `business_date`,
                `disbursed_amount`,
                `collection_amount`,
                `achievement`
            FROM {LOAN_TABLE_SQL}
            WHERE `id` = %s
            ORDER BY `loan_id` DESC
            """,
            (member_id,)
        )

        previous_loans = cursor.fetchall()

        same_group_loans = []

        for loan in previous_loans:

            previous_group = get_loan_group(
                loan.get("loan_type")
            )

            if previous_group == selected_group:
                same_group_loans.append(loan)

        blocking_loans = []

        for loan in same_group_loans:

            loan_status = str(
                loan.get("status") or ""
            ).strip().lower()

            if loan_status in ["in progress", "overdue"]:
                blocking_loans.append(loan)

        if blocking_loans:

            details = []

            for loan in blocking_loans:
                details.append(
                    f"Loan ID {loan['loan_id']} "
                    f"({loan['loan_type']}, {loan['status']})"
                )

            return {
                "allowed": False,
                "message": (
                    "The member already has an outstanding loan "
                    f"in Group {selected_group}: "
                    + "; ".join(details)
                ),
                "previous_loans": same_group_loans
            }

        return {
            "allowed": True,
            "message": (
                f"No outstanding loan found in Group {selected_group}. "
                "The member may proceed to the capital eligibility check."
            ),
            "previous_loans": same_group_loans
        }

    finally:
        cursor.close()
        conn.close()


# ============================================================
# COMPLETE LOAN ELIGIBILITY CHECK
# ============================================================
def check_loan_eligibility(
    member_id,
    selected_loan_type,
    achievement=None
):

    config = LOAN_LEVELS.get(selected_loan_type)

    if not config:
        return {
            "eligible": False,
            "achievement": 0,
            "required_capital": 0,
            "group": None,
            "message": "Invalid loan level."
        }

    required_capital = float(config["capital"])
    selected_group = config["group"]

    # Load achievement from member table if not supplied.
    if achievement is None:

        achievement = get_member_achievement(member_id)

    if achievement is None:

        return {
            "eligible": False,
            "achievement": 0,
            "required_capital": required_capital,
            "group": selected_group,
            "message": (
                f"Member ID {member_id} was not found in "
                f"{MEMBER_TABLE}, or the achievement value is missing."
            )
        }

    achievement = float(achievement or 0)

    # Check previous loans in the selected group.
    previous_check = check_previous_loan(
        member_id,
        selected_loan_type
    )

    if not previous_check["allowed"]:

        return {
            "eligible": False,
            "achievement": achievement,
            "required_capital": required_capital,
            "group": selected_group,
            "message": previous_check["message"]
        }

    # Compare member achievement with minimum required capital.
    if achievement < required_capital:

        shortage = required_capital - achievement

        return {
            "eligible": False,
            "achievement": achievement,
            "required_capital": required_capital,
            "group": selected_group,
            "message": (
                f"Insufficient achievement. The member needs "
                f"{shortage:,.2f} ETB more to qualify."
            )
        }

    return {
        "eligible": True,
        "achievement": achievement,
        "required_capital": required_capital,
        "group": selected_group,
        "message": (
            f"Eligible for {selected_loan_type}. "
            f"Member achievement is {achievement:,.2f} ETB "
            f"and the required minimum is "
            f"{required_capital:,.2f} ETB."
        )
    }


# ============================================================
# REGISTER NEW LOAN
# ============================================================
def register_loan(data):

    conn = get_db_connection()
    cursor = conn.cursor()

    try:

        # Recheck eligibility immediately before registration.
        eligibility = check_loan_eligibility(
            data["id"],
            data["loan_type"]
        )

        if not eligibility["eligible"]:
            raise ValueError(eligibility["message"])

        loan_id = get_next_loan_id(cursor)

        schema = get_table_schema()

        columns = [
            "loan_id",
            "business_date",
            "id",
            "loan_type",
            "disbursed_amount",
            "interest_rate",
            "interest_amount",
            "collection_amount",
            "from_account",
            "to_account",
            "due_date",
            "phone_no",
            "status"
        ]

        values = [
            convert_value("loan_id", loan_id),
            format_date_for_column(
                "business_date",
                data["business_date"]
            ),
            convert_value("id", data["id"]),
            data["loan_type"],
            data["disbursed_amount"],
            data["interest_rate"],
            data["interest_amount"],
            data["collection_amount"],
            convert_value("from_account", data["from_account"]),
            convert_value("to_account", data["to_account"]),
            format_date_for_column("due_date", data["due_date"]),
            convert_value("phone_no", data["phone_no"]),
            data["status"]
        ]

        # Repayment achievement starts at zero.
        if "achievement" in schema:

            columns.append("achievement")
            values.append(0.00)

        column_sql = ", ".join(
            f"`{column}`" for column in columns
        )

        placeholders = ", ".join(
            ["%s"] * len(values)
        )

        sql = f"""
            INSERT INTO {LOAN_TABLE_SQL}
            ({column_sql})
            VALUES ({placeholders})
        """

        cursor.execute(sql, values)
        conn.commit()

        return loan_id

    except Exception:

        conn.rollback()
        raise

    finally:
        cursor.close()
        conn.close()


# ============================================================
# LOAD LOAN HISTORY
# ============================================================
def load_loan_history():

    conn = get_db_connection()

    try:

        schema = get_table_schema()

        achievement_column = (
            "`achievement`"
            if "achievement" in schema
            else "0 AS `achievement`"
        )

        query = f"""
            SELECT
                `loan_id`,
                `business_date`,
                `id`,
                `loan_type`,
                `disbursed_amount`,
                `interest_rate`,
                `interest_amount`,
                `collection_amount`,
                {achievement_column},
                `from_account`,
                `to_account`,
                `due_date`,
                `phone_no`,
                `status`
            FROM {LOAN_TABLE_SQL}
            ORDER BY `loan_id` DESC
        """

        return pd.read_sql(query, conn)

    finally:
        conn.close()


# ============================================================
# FIND LOAN USING PRIMARY KEY loan_id
# ============================================================
def find_loan(loan_id):

    conn = get_db_connection()

    try:

        query = f"""
            SELECT *
            FROM {LOAN_TABLE_SQL}
            WHERE `loan_id` = %s
        """

        return pd.read_sql(
            query,
            conn,
            params=(loan_id,)
        )

    finally:
        conn.close()


# ============================================================
# UPDATE LOAN STATUS
# ============================================================
def update_loan_status(loan_id, new_status):

    conn = get_db_connection()
    cursor = conn.cursor()

    try:

        cursor.execute(
            f"""
            UPDATE {LOAN_TABLE_SQL}
            SET `status` = %s
            WHERE `loan_id` = %s
            """,
            (new_status, loan_id)
        )

        affected_rows = cursor.rowcount
        conn.commit()

        return affected_rows

    except Exception:

        conn.rollback()
        raise

    finally:
        cursor.close()
        conn.close()


# ============================================================
# UPDATE LOAN DUE DATE
# ============================================================
def update_loan_due_date(loan_id, new_due_date):

    conn = get_db_connection()
    cursor = conn.cursor()

    try:

        formatted_due_date = format_date_for_column(
            "due_date",
            new_due_date
        )

        cursor.execute(
            f"""
            UPDATE {LOAN_TABLE_SQL}
            SET `due_date` = %s
            WHERE `loan_id` = %s
            """,
            (formatted_due_date, loan_id)
        )

        affected_rows = cursor.rowcount
        conn.commit()

        return affected_rows

    except Exception:

        conn.rollback()
        raise

    finally:
        cursor.close()
        conn.close()


# ============================================================
# SIDEBAR NAVIGATION
# ============================================================
st.sidebar.title("Navigation")

page = st.sidebar.radio(
    "Select Page",
    [
        "Register New Loan",
        "Loan History",
        "Update Loan Status",
        "Update Due Date"
    ]
)


# ============================================================
# PAGE 1: REGISTER NEW LOAN
# ============================================================
if page == "Register New Loan":

    st.header("📝 Register New Short-Term Loan")

    try:

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            displayed_next_loan_id = get_next_loan_id(cursor)
        finally:
            cursor.close()
            conn.close()

    except Exception as e:

        displayed_next_loan_id = None
        st.warning(f"Loan ID preview unavailable: {e}")

    col1, col2 = st.columns(2)

    with col1:

        st.subheader("Loan Information")

        if displayed_next_loan_id is not None:

            st.number_input(
                "Next Loan ID",
                value=displayed_next_loan_id,
                disabled=True
            )

        record_id = st.number_input(
            "Member ID",
            min_value=1,
            step=1,
            value=None,
            placeholder="Enter member ID",
            key="register_member_id"
        )

        business_date = st.date_input(
            "Business Date",
            value=date.today()
        )

        loan_type = st.selectbox(
            "Loan Level",
            list(LOAN_LEVELS.keys())
        )

        loan_config = LOAN_LEVELS[loan_type]

        loan_principal = loan_config["amount"]
        interest_rate = loan_config["rate"]
        loan_term = loan_config["term"]
        required_capital = loan_config["capital"]
        loan_group = loan_config["group"]

        interest_amount = (
            loan_principal * interest_rate / 100
        )

        disbursed_amount = (
            loan_principal - interest_amount
        )

        collection_amount = loan_principal

        due_date = business_date + timedelta(
            days=loan_term
        )

        st.number_input(
            "Original Loan Principal (ETB)",
            value=float(loan_principal),
            disabled=True
        )

        st.number_input(
            "Disbursed Amount (ETB)",
            value=float(disbursed_amount),
            disabled=True
        )

        st.number_input(
            "Interest Rate (%)",
            value=float(interest_rate),
            disabled=True
        )

        st.number_input(
            "Interest Amount (ETB)",
            value=float(interest_amount),
            disabled=True
        )

        st.number_input(
            "Collection Amount (ETB)",
            value=float(collection_amount),
            disabled=True
        )

        st.number_input(
            "Minimum Required Achievement (ETB)",
            value=float(required_capital),
            disabled=True
        )

        st.info(
            f"Loan term: {loan_term} days | "
            f"Loan Group: {loan_group}"
        )

    with col2:

        st.subheader("Account Information")

        from_account = st.text_input(
            "From Account",
            value=DEFAULT_FROM_ACCOUNT
        )

        to_account = st.text_input(
            "To Account"
        )

        phone_no = st.text_input(
            "Phone Number"
        )

        st.date_input(
            "Due Date",
            value=due_date,
            disabled=True
        )

        status = st.selectbox(
            "Loan Status",
            STATUSES,
            index=0
        )

    # --------------------------------------------------------
    # MEMBER ELIGIBILITY PREVIEW
    # --------------------------------------------------------
    st.divider()
    st.subheader("🔍 Member Loan Eligibility")

    eligibility = None

    if record_id is not None:

        try:

            member_achievement = get_member_achievement(
                int(record_id)
            )

            if member_achievement is None:

                st.error(
                    f"Member ID {int(record_id)} was not found "
                    f"in {MEMBER_TABLE}, or achievement is missing."
                )

            else:

                eligibility = check_loan_eligibility(
                    int(record_id),
                    loan_type,
                    member_achievement
                )

                metric1, metric2, metric3 = st.columns(3)

                metric1.metric(
                    "Member Achievement",
                    f"{member_achievement:,.2f} ETB"
                )

                metric2.metric(
                    "Required Achievement",
                    f"{required_capital:,.2f} ETB"
                )

                metric3.metric(
                    "Achievement Difference",
                    f"{member_achievement - required_capital:,.2f} ETB"
                )

                if eligibility["eligible"]:

                    st.success(
                        "✅ " + eligibility["message"]
                    )

                else:

                    st.error(
                        "❌ " + eligibility["message"]
                    )

        except Exception as e:

            st.error(
                f"Unable to check member eligibility: {e}"
            )

    else:

        st.info(
            "Enter a Member ID to check the member's achievement "
            "and previous loan status."
        )

    # --------------------------------------------------------
    # REGISTRATION FORM SUBMISSION
    # --------------------------------------------------------
    submitted = st.button(
        "Register Loan",
        type="primary",
        use_container_width=True
    )

    if submitted:

        if record_id is None:

            st.error("Please enter the member ID.")

        elif not to_account.strip():

            st.error("Please enter the recipient account number.")

        elif not phone_no.strip():

            st.error("Please enter the phone number.")

        elif not from_account.strip():

            st.error("Please enter the source account number.")

        else:

            try:

                # Always perform a fresh eligibility check.
                final_eligibility = check_loan_eligibility(
                    int(record_id),
                    loan_type
                )

                if not final_eligibility["eligible"]:

                    st.error(
                        "Loan registration rejected: "
                        + final_eligibility["message"]
                    )

                else:

                    loan_data = {
                        "id": int(record_id),
                        "business_date": business_date,
                        "loan_type": loan_type,
                        "disbursed_amount": disbursed_amount,
                        "interest_rate": interest_rate,
                        "interest_amount": interest_amount,
                        "collection_amount": collection_amount,
                        "from_account": from_account.strip(),
                        "to_account": to_account.strip(),
                        "due_date": due_date,
                        "phone_no": phone_no.strip(),
                        "status": status
                    }

                    generated_loan_id = register_loan(
                        loan_data
                    )

                    st.success(
                        f"Loan registered successfully! "
                        f"Loan ID: {generated_loan_id} | "
                        f"Member ID: {record_id}"
                    )

                    st.cache_data.clear()

            except Exception as e:

                st.error(
                    f"Registration failed: {e}"
                )


# ============================================================
# PAGE 2: LOAN HISTORY
# ============================================================
elif page == "Loan History":

    st.header("📋 Loan History")

    try:

        df = load_loan_history()

        if df.empty:

            st.info("No loan records found.")

        else:

            col1, col2, col3 = st.columns(3)

            col1.metric(
                "Total Loans",
                len(df)
            )

            col2.metric(
                "Total Disbursed (ETB)",
                f"{pd.to_numeric(df['disbursed_amount'], errors='coerce').sum():,.2f}"
            )

            col3.metric(
                "Total Collection (ETB)",
                f"{pd.to_numeric(df['collection_amount'], errors='coerce').sum():,.2f}"
            )

            st.divider()

            search = st.text_input(
                "Search by Loan ID, Member ID, Account, or Phone"
            )

            if search:

                mask = df.astype(str).apply(
                    lambda col: col.str.contains(
                        search,
                        case=False,
                        na=False
                    )
                ).any(axis=1)

                df = df[mask]

            status_filter = st.multiselect(
                "Filter by Status",
                options=sorted(
                    df["status"].dropna().astype(str).unique().tolist()
                )
            )

            if status_filter:

                df = df[
                    df["status"].astype(str).isin(status_filter)
                ]

            st.dataframe(
                df,
                use_container_width=True,
                hide_index=True
            )

            csv_data = df.to_csv(
                index=False
            ).encode("utf-8")

            st.download_button(
                "Download Loan History CSV",
                data=csv_data,
                file_name="EGSA2025_loan_history.csv",
                mime="text/csv"
            )

    except Exception as e:

        st.error(f"Unable to load loan history: {e}")


# ============================================================
# PAGE 3: UPDATE LOAN STATUS
# ============================================================
elif page == "Update Loan Status":

    st.header("🔄 Update Loan Status")

    st.write(
        "Enter the Loan ID (primary key) to find and update "
        "a specific loan record."
    )

    loan_id_input = st.number_input(
        "Enter Loan ID",
        min_value=1,
        step=1,
        value=None,
        placeholder="Example: 31",
        key="status_loan_id"
    )

    if st.button(
        "Find Loan",
        use_container_width=True,
        key="find_status_loan"
    ):

        if loan_id_input is None:

            st.warning("Please enter the Loan ID.")

        else:

            try:

                found = find_loan(int(loan_id_input))

                if found.empty:

                    st.error(
                        f"No loan found with Loan ID {int(loan_id_input)}."
                    )

                    st.session_state.pop(
                        "selected_loan",
                        None
                    )

                else:

                    st.session_state["selected_loan"] = (
                        found.iloc[0].to_dict()
                    )

            except Exception as e:

                st.error(f"Search failed: {e}")

    if "selected_loan" in st.session_state:

        loan = st.session_state["selected_loan"]

        st.divider()
        st.subheader("Loan Details")

        details = pd.DataFrame(
            [
                {"Field": "Loan ID", "Value": loan.get("loan_id")},
                {"Field": "Member ID", "Value": loan.get("id")},
                {"Field": "Loan Type", "Value": loan.get("loan_type")},
                {"Field": "Business Date", "Value": loan.get("business_date")},
                {"Field": "Disbursed Amount", "Value": loan.get("disbursed_amount")},
                {"Field": "Interest Rate", "Value": loan.get("interest_rate")},
                {"Field": "Interest Amount", "Value": loan.get("interest_amount")},
                {"Field": "Collection Amount", "Value": loan.get("collection_amount")},
                {"Field": "Repayment Achievement", "Value": loan.get("achievement")},
                {"Field": "Current Status", "Value": loan.get("status")}
            ]
        )

        st.dataframe(
            details,
            use_container_width=True,
            hide_index=True
        )

        current_status = str(
            loan.get("status", "In Progress")
        ).strip().lower()

        status_lookup = {
            item.lower(): item
            for item in STATUSES
        }

        selected_status = status_lookup.get(
            current_status,
            "In Progress"
        )

        new_status = st.selectbox(
            "Select New Status",
            STATUSES,
            index=STATUSES.index(selected_status),
            key=f"new_status_{loan['loan_id']}"
        )

        if st.button(
            "Update Loan Status",
            type="primary",
            use_container_width=True,
            key="update_status_button"
        ):

            try:

                affected = update_loan_status(
                    loan["loan_id"],
                    new_status
                )

                if affected > 0:

                    st.success(
                        f"Loan ID {loan['loan_id']} status "
                        f"updated to {new_status}."
                    )

                    st.session_state.pop(
                        "selected_loan",
                        None
                    )

                    st.cache_data.clear()

                else:

                    st.info(
                        "No change was necessary. "
                        "The loan may already have this status."
                    )

            except Exception as e:

                st.error(f"Status update failed: {e}")


# ============================================================
# PAGE 4: UPDATE LOAN DUE DATE
# ============================================================
elif page == "Update Due Date":

    st.header("📅 Update Loan Due Date")

    st.write(
        "Enter the Loan ID (primary key) to find and update "
        "the due date of a specific loan record."
    )

    loan_id_input = st.number_input(
        "Enter Loan ID",
        min_value=1,
        step=1,
        value=None,
        placeholder="Example: 31",
        key="due_date_loan_id"
    )

    if st.button(
        "Find Loan",
        use_container_width=True,
        key="find_due_date_loan"
    ):

        if loan_id_input is None:

            st.warning("Please enter the Loan ID.")

        else:

            try:

                found = find_loan(int(loan_id_input))

                if found.empty:

                    st.error(
                        f"No loan found with Loan ID "
                        f"{int(loan_id_input)}."
                    )

                    st.session_state.pop(
                        "selected_due_date_loan",
                        None
                    )

                else:

                    st.session_state["selected_due_date_loan"] = (
                        found.iloc[0].to_dict()
                    )

            except Exception as e:

                st.error(f"Search failed: {e}")

    if "selected_due_date_loan" in st.session_state:

        loan = st.session_state["selected_due_date_loan"]

        st.divider()
        st.subheader("Loan Details")

        details = pd.DataFrame(
            [
                {"Field": "Loan ID", "Value": loan.get("loan_id")},
                {"Field": "Member ID", "Value": loan.get("id")},
                {"Field": "Loan Type", "Value": loan.get("loan_type")},
                {"Field": "Business Date", "Value": loan.get("business_date")},
                {"Field": "Disbursed Amount", "Value": loan.get("disbursed_amount")},
                {"Field": "Interest Rate", "Value": loan.get("interest_rate")},
                {"Field": "Interest Amount", "Value": loan.get("interest_amount")},
                {"Field": "Collection Amount", "Value": loan.get("collection_amount")},
                {"Field": "Current Due Date", "Value": loan.get("due_date")},
                {"Field": "Current Status", "Value": loan.get("status")}
            ]
        )

        st.dataframe(
            details,
            use_container_width=True,
            hide_index=True
        )

        current_due_date = pd.to_datetime(
            loan.get("due_date"),
            errors="coerce"
        )

        if pd.isna(current_due_date):
            current_due_date = date.today()
        else:
            current_due_date = current_due_date.date()

        new_due_date = st.date_input(
            "Select New Due Date",
            value=current_due_date,
            key=f"new_due_date_{loan['loan_id']}"
        )

        if st.button(
            "Update Loan Due Date",
            type="primary",
            use_container_width=True,
            key="update_due_date_button"
        ):

            try:

                affected = update_loan_due_date(
                    loan["loan_id"],
                    new_due_date
                )

                if affected > 0:

                    st.success(
                        f"Loan ID {loan['loan_id']} due date "
                        f"successfully updated to "
                        f"{new_due_date.strftime('%d-%b-%Y')}."
                    )

                    st.session_state.pop(
                        "selected_due_date_loan",
                        None
                    )

                    st.cache_data.clear()

                else:

                    st.info(
                        "No change was necessary. "
                        "The due date may already be the selected date."
                    )

            except Exception as e:

                st.error(
                    f"Due date update failed: {e}"
                )


# ============================================================
# FOOTER
# ============================================================
st.sidebar.divider()
st.sidebar.caption("EGSA2025 | Short-Term Loan Management")
st.sidebar.caption("Database: TiDB Cloud")
