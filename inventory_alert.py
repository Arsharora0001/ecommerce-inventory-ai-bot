import json
import os
import sys
from pathlib import Path
from typing import List, Dict, Any

import boto3
import requests
from dotenv import load_dotenv

# Load env from .env
load_dotenv()

INVENTORY_FILE = Path(__file__).parent / "inventory.json"
SNS_TOPIC_ARN = os.getenv("SNS_TOPIC_ARN")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3")


def load_inventory(file_path: Path) -> Dict[str, Any]:
    if not file_path.exists():
        raise FileNotFoundError(f"Inventory file not found: {file_path}")
    with file_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if "items" not in data or not isinstance(data["items"], list):
        raise ValueError("Inventory JSON must contain an 'items' list")
    return data


def find_low_stock_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    low_stock = []
    for item in items:
        stock = item.get("stock")
        reorder_level = item.get("reorder_level")
        if stock is None or reorder_level is None:
            continue
        if stock <= reorder_level:
            low_stock.append(item)
    return low_stock


def generate_email_body_with_ollama(low_stock_items: List[Dict[str, Any]]) -> str:
    if not low_stock_items:
        return "All inventory levels are healthy. No low-stock items detected."

    summary_lines = []
    for item in low_stock_items:
        summary_lines.append(
            f"- {item.get('name', 'Unknown Item')} "
            f"(SKU: {item.get('sku', 'N/A')}): "
            f"Stock = {item.get('stock', 'N/A')}, "
            f"Reorder level = {item.get('reorder_level', 'N/A')}"
        )
    summary_text = "\n".join(summary_lines)

    prompt = f"""
You are an operations assistant for an e-commerce company.

We have detected items that are at or below their reorder level. 
Write a short, clear email to the inventory/ops team summarizing which items are low, 
their stock vs reorder levels, and ask them to plan a reorder.

Data:
{summary_text}

Email style:
- Subject line suggestion
- Friendly but professional
- 2-4 short paragraphs
- Bullet list of low-stock items
"""

    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()
        email_body = data.get("response") or data.get("output")
        if not email_body:
            raise ValueError("Ollama returned empty response")
        return email_body.strip()
    except Exception as e:
        print(f"[WARN] Ollama generation failed: {e}", file=sys.stderr)
        return (
            "Low-stock inventory alert:\n\n"
            "The following items are at or below their reorder levels:\n\n"
            f"{summary_text}\n\n"
            "Please review and create purchase orders as needed.\n"
        )


def publish_sns_email(subject: str, message: str) -> None:
    if not SNS_TOPIC_ARN:
        raise EnvironmentError("SNS_TOPIC_ARN environment variable is not set")
    sns = boto3.client("sns")
    response = sns.publish(
        TopicArn=SNS_TOPIC_ARN,
        Subject=subject[:100],
        Message=message,
    )
    print(f"[INFO] SNS message published. MessageId: {response.get('MessageId')}")


def main():
    try:
        inventory = load_inventory(INVENTORY_FILE)
        low_stock_items = find_low_stock_items(inventory["items"])

        if not low_stock_items:
            print("[INFO] No low-stock items. No alert sent.")
            return

        print(f"[INFO] Found {len(low_stock_items)} low-stock items. Generating alert...")

        email_body = generate_email_body_with_ollama(low_stock_items)
        subject = "E-commerce Inventory Alert: Low-Stock Items Detected"

        publish_sns_email(subject, email_body)

    except Exception as e:
        print(f"[ERROR] Inventory alert script failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
