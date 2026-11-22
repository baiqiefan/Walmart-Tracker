import os 
import requests
import pandas as pd 
from dotenv import load_dotenv
load_dotenv()
key = os.environ["MOSTLYRIGHT_USE_KEY"]

TABLE_ID = "c9814ce8-03ce-4ff8-8ec6-fce624b89dca"
url = f"https://mostlyright.md/api/v2/public/tables/{TABLE_ID}/query"
body = {"columns": ["store_id", "state", "date", "z"],
        "filters": [{"column": "state", "operator": "eq", "value": "TX"}],
        "limit": 5}

headers = {"x-api-key": key} 

resp = requests.post(
    url,
    json=body,
    headers = headers,
    timeout = 30
)

resp.raise_for_status()

print(resp.json().keys())

data = resp.json()
print(data["columns"])
print(data["rows"])
print(data["next_cursor"])
print(data["table"])

column_names = [col["name"] for col in data["columns"]]

df = pd.DataFrame(data["rows"], columns=column_names)

df["date"] = pd.to_datetime(df["date"])

print(df.dtypes)
print(df)

