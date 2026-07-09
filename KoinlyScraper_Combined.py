from datetime import datetime
from dateutil import parser as date_parser
from playwright.async_api import async_playwright
from tkinter import filedialog, messagebox
import asyncio
import csv
import hashlib
import json
import os
import platform
import re
import sys
import threading
import time
import tkinter as tk


# ------------------------------------------------------------
# --- FROM parser.py
# ------------------------------------------------------------


# Currency symbol mapping
CURRENCY_MAP = {
    '$': 'USD',
    '€': 'EUR',
    '£': 'GBP',
    '¥': 'JPY',
    '₹': 'INR'
}

def parse_date(date_str):
    """
    Parses a date string from various formats and returns it in 'DD/MM/YYYY HH:MM' format.
    Returns None if parsing fails.
    """
    if not date_str:
        return None
    try:
        # Standardize string formatting
        clean_str = date_str.strip()
        # Parse using python-dateutil which handles a vast range of standard date formats
        dt = date_parser.parse(clean_str)
        return dt.strftime('%d/%m/%Y %H:%M')
    except Exception:
        # Try a regex-based fallback for custom formats if dateutil fails
        try:
            # Look for DD Month YYYY, HH:MM
            # e.g., "05 May 2021, 15:52" or "May 05, 2021 15:52"
            dt = date_parser.parse(clean_str, fuzzy=True)
            return dt.strftime('%d/%m/%Y %H:%M')
        except Exception:
            return None

def clean_quantity(qty_str):
    """
    Cleans a quantity string by removing commas, spaces, currency symbols.
    Returns float or None.
    """
    if not qty_str:
        return None
    try:
        # Remove commas
        clean_str = qty_str.replace(',', '').strip()
        # Find first decimal number (optional minus, digits, optional dot, optional digits)
        match = re.search(r'-?\d+\.?\d*', clean_str)
        if match:
            return float(match.group(0))
    except Exception:
        pass
    return None

def clean_token(token_str, qty_str=""):
    """
    Cleans a token string, resolving currency symbols if present.
    """
    if not token_str:
        # Check if the quantity string had a currency symbol
        if qty_str:
            for symbol, code in CURRENCY_MAP.items():
                if symbol in qty_str:
                    return code
        return None
    
    token = token_str.strip().upper()
    # If the token itself is a currency symbol
    if token in CURRENCY_MAP:
        return CURRENCY_MAP[token]
    
    # Strip any brackets or special characters
    token = re.sub(r'[^A-Z0-9-]', '', token)
    return token if token else None

def parse_api_transaction(tx_dict):
    """
    Parses a single transaction from the Koinly internal API JSON response dictionary.
    Returns a list of dicts (since a Transfer is split into 2 rows, while others return 1 row).
    
    Each returned dict has keys:
    'Date Time', 'Transaction Type', 'Deposit Quantity', 'Deposit Token', 'Send Quantity', 'Send Token',
    'Koinly ID', 'Transaction Hash', 'From Address', 'To Address'
    """
    # 1. Date extraction
    raw_date = tx_dict.get('date') or tx_dict.get('created_at') or tx_dict.get('timestamp')
    formatted_date = parse_date(raw_date)
    if not formatted_date:
        # Try finding date in parent or nested fields if necessary
        formatted_date = datetime.now().strftime('%d/%m/%Y %H:%M')

    # 2. Extract Send (From) Side
    send_qty = None
    send_token = None
    from_data = tx_dict.get('from')
    if isinstance(from_data, dict):
        send_qty = clean_quantity(str(from_data.get('amount', '')))
        curr = from_data.get('currency')
        if isinstance(curr, dict):
            send_token = clean_token(curr.get('symbol'))
        else:
            send_token = clean_token(str(curr))
    elif from_data:
        # If flat field
        send_qty = clean_quantity(str(tx_dict.get('from_amount', '')))
        send_token = clean_token(str(tx_dict.get('from_currency_symbol', '')))

    # 3. Extract Deposit (To) Side
    dep_qty = None
    dep_token = None
    to_data = tx_dict.get('to')
    if isinstance(to_data, dict):
        dep_qty = clean_quantity(str(to_data.get('amount', '')))
        curr = to_data.get('currency')
        if isinstance(curr, dict):
            dep_token = clean_token(curr.get('symbol'))
        else:
            dep_token = clean_token(str(curr))
    elif to_data:
        # If flat field
        dep_qty = clean_quantity(str(tx_dict.get('to_amount', '')))
        dep_token = clean_token(str(tx_dict.get('to_currency_symbol', '')))

    # 4. Extract Koinly Transaction ID
    tx_id = tx_dict.get('id') or tx_dict.get('_id')
    if tx_id:
        tx_id = str(tx_id).strip()

    # 4a. Extract Transaction Hash
    tx_hash = (
        tx_dict.get('txhash') or
        tx_dict.get('tx_hash') or
        tx_dict.get('hash') or
        tx_dict.get('transaction_hash') or
        tx_dict.get('txid') or
        tx_dict.get('blockchain_txid')
    )
    if tx_hash:
        tx_hash = str(tx_hash).strip()

    # 4b. Extract From Address (source wallet/address)
    from_address = None
    from_wallet = tx_dict.get('from_wallet') or tx_dict.get('from')
    if isinstance(from_wallet, dict):
        from_address = (
            from_wallet.get('address') or
            from_wallet.get('wallet_address') or
            from_wallet.get('public_address')
        )
    if not from_address:
        from_address = (
            tx_dict.get('from_address') or
            tx_dict.get('sender_address') or
            tx_dict.get('sender')
        )
    if from_address:
        from_address = str(from_address).strip()

    # 4c. Extract To Address (destination wallet/address)
    to_address = None
    to_wallet = tx_dict.get('to_wallet') or tx_dict.get('to')
    if isinstance(to_wallet, dict):
        to_address = (
            to_wallet.get('address') or
            to_wallet.get('wallet_address') or
            to_wallet.get('public_address')
        )
    if not to_address:
        to_address = (
            tx_dict.get('to_address') or
            tx_dict.get('recipient_address') or
            tx_dict.get('recipient')
        )
    if to_address:
        to_address = str(to_address).strip()

    # 5. Determine Transaction Type based on flows and type tags
    raw_type = str(tx_dict.get('type') or tx_dict.get('label') or tx_dict.get('category') or '').strip().lower()
    
    has_send = send_qty is not None
    has_dep = dep_qty is not None
    
    if has_send and has_dep:
        if raw_type == 'transfer':
            tx_type = 'Transfer'
        elif raw_type == 'buy':
            tx_type = 'Buy'
        elif raw_type == 'sell':
            tx_type = 'Sell'
        elif raw_type in ['exchange', 'trade']:
            tx_type = 'Exchange'
        else:
            tx_type = 'Exchange'
    elif has_send:
        tx_type = 'Send'
    elif has_dep:
        tx_type = 'Deposit'
    else:
        # Fallback if quantities couldn't be cleaned
        if raw_type in ['withdrawal', 'send']:
            tx_type = 'Send'
        else:
            tx_type = 'Deposit'

    # 6. Process based on Type and formatting rules
    results = []
    
    if tx_type == 'Transfer':
        # Split transfer into Deposit and Send rows
        # Deposit side
        if dep_qty is not None:
            results.append({
                'Date Time': formatted_date,
                'Transaction Type': 'Deposit',
                'Deposit Quantity': dep_qty,
                'Deposit Token': dep_token,
                'Send Quantity': None,
                'Send Token': None,
                'Koinly ID': tx_id,
                'Transaction Hash': tx_hash,
                'From Address': from_address,
                'To Address': to_address
            })
        # Send side
        if send_qty is not None:
            results.append({
                'Date Time': formatted_date,
                'Transaction Type': 'Send',
                'Deposit Quantity': None,
                'Deposit Token': None,
                'Send Quantity': send_qty,
                'Send Token': send_token,
                'Koinly ID': tx_id,
                'Transaction Hash': tx_hash,
                'From Address': from_address,
                'To Address': to_address
            })
    elif tx_type == 'Exchange':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Exchange',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': send_qty,
            'Send Token': send_token,
            'Koinly ID': tx_id,
            'Transaction Hash': tx_hash,
            'From Address': from_address,
            'To Address': to_address
        })
    elif tx_type == 'Buy':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Buy',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': send_qty,
            'Send Token': send_token,
            'Koinly ID': tx_id,
            'Transaction Hash': tx_hash,
            'From Address': from_address,
            'To Address': to_address
        })
    elif tx_type == 'Sell':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Sell',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': send_qty,
            'Send Token': send_token,
            'Koinly ID': tx_id,
            'Transaction Hash': tx_hash,
            'From Address': from_address,
            'To Address': to_address
        })
    elif tx_type == 'Send':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Send',
            'Deposit Quantity': None,
            'Deposit Token': None,
            'Send Quantity': send_qty,
            'Send Token': send_token,
            'Koinly ID': tx_id,
            'Transaction Hash': tx_hash,
            'From Address': from_address,
            'To Address': to_address
        })
    else: # Deposit
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Deposit',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': None,
            'Send Token': None,
            'Koinly ID': tx_id,
            'Transaction Hash': tx_hash,
            'From Address': from_address,
            'To Address': to_address
        })

    return results

def parse_dom_text_transaction(row_text):
    """
    Fallback parser that parses the unstructured text content of a DOM transaction row.
    Returns a list of dicts.
    """
    row_text = row_text.replace('\n', ' ').strip()
    
    # 1. Extract Date
    # Match time (HH:MM) and date patterns
    # e.g., "05 May 2021, 15:52" or "May 05, 2021 15:52" or "2021-05-05 15:52"
    date_match = re.search(r'(\d{1,2}\s+[A-Za-z]{3,}\s+\d{4},?\s+\d{2}:\d{2})|([A-Za-z]{3,}\s+\d{1,2},?\s+\d{4},?\s+\d{2}:\d{2})|(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})|(\d{1,2}/\d{1,2}/\d{2,4}\s+\d{2}:\d{2})', row_text)
    
    formatted_date = None
    if date_match:
        formatted_date = parse_date(date_match.group(0))
        # Remove date portion from row_text so it doesn't interfere with amount/token parsing
        row_text = row_text.replace(date_match.group(0), " ")
    else:
        # Fallback search for any 15:52 time and fuzzy date
        time_match = re.search(r'\d{2}:\d{2}', row_text)
        if time_match:
            formatted_date = datetime.now().strftime('%d/%m/%Y %H:%M')
 
    if not formatted_date:
        formatted_date = datetime.now().strftime('%d/%m/%Y %H:%M')

    # 2. Extract Type Hint from text
    types_to_check = ['Exchange', 'Trade', 'Buy', 'Sell', 'Transfer', 'Deposit', 'Withdrawal', 'Send']
    raw_type_hint = 'deposit'
    for t in types_to_check:
        if re.search(r'\b' + t + r'\b', row_text, re.IGNORECASE):
            raw_type_hint = t.lower()
            # Remove type string to avoid token confusion
            row_text = re.sub(r'\b' + t + r'\b', ' ', row_text, flags=re.IGNORECASE)
            break

    # 3. Extract Sent/Received Amounts and Tokens
    sent_qty = None
    sent_token = None
    dep_qty = None
    dep_token = None

    sent_pattern = r'(?:[Ss]ent|[Ww]ithdrawal|[Ff]rom|[Ss]end):?\s*([$€£¥₹]?)\s*([\d,.]+)\s*([A-Z0-9-]{2,10})?'
    recv_pattern = r'(?:[Rr]eceived|[Dd]eposit|[Tt]o):?\s*([$€£¥₹]?)\s*([\d,.]+)\s*([A-Z0-9-]{2,10})?'

    sent_match = re.search(sent_pattern, row_text)
    recv_match = re.search(recv_pattern, row_text)

    if sent_match:
        sym, qty_s, tok_s = sent_match.groups()
        sent_qty = clean_quantity(qty_s)
        sent_token = clean_token(tok_s, qty_str=sym)
    
    if recv_match:
        sym, qty_s, tok_s = recv_match.groups()
        dep_qty = clean_quantity(qty_s)
        dep_token = clean_token(tok_s, qty_str=sym)

    # Fallback: if we didn't find Sent/Received explicit headers, but we have numbers + tokens:
    if sent_qty is None and dep_qty is None:
        candidates = re.findall(r'([$€£¥₹]?)\s*([\d,.]+)\s*([A-Z0-9]{2,})', row_text)
        if candidates:
            if raw_type_hint in ['withdrawal', 'send']:
                sym, qty_s, tok_s = candidates[0]
                sent_qty = clean_quantity(qty_s)
                sent_token = clean_token(tok_s, qty_str=sym)
            elif raw_type_hint == 'deposit':
                sym, qty_s, tok_s = candidates[0]
                dep_qty = clean_quantity(qty_s)
                dep_token = clean_token(tok_s, qty_str=sym)
            elif len(candidates) >= 2:
                sym1, qty1, tok1 = candidates[0]
                sym2, qty2, tok2 = candidates[1]
                sent_qty = clean_quantity(qty1)
                sent_token = clean_token(tok1, qty_str=sym1)
                dep_qty = clean_quantity(qty2)
                dep_token = clean_token(tok2, qty_str=sym2)

    # 4. Classify Type based on presence of flow amounts
    has_send = sent_qty is not None
    has_dep = dep_qty is not None
    
    if has_send and has_dep:
        if raw_type_hint == 'transfer':
            tx_type = 'Transfer'
        elif raw_type_hint == 'buy':
            tx_type = 'Buy'
        elif raw_type_hint == 'sell':
            tx_type = 'Sell'
        else:
            tx_type = 'Exchange'
    elif has_send:
        tx_type = 'Send'
    elif has_dep:
        tx_type = 'Deposit'
    else:
        if raw_type_hint in ['withdrawal', 'send']:
            tx_type = 'Send'
        else:
            tx_type = 'Deposit'

    # 5. Generate results based on Type and formatting rules
    results = []

    if tx_type == 'Transfer':
        # Split transfer
        if dep_qty is not None:
            results.append({
                'Date Time': formatted_date,
                'Transaction Type': 'Deposit',
                'Deposit Quantity': dep_qty,
                'Deposit Token': dep_token,
                'Send Quantity': None,
                'Send Token': None,
                'Koinly ID': None,
                'Transaction Hash': None,
                'From Address': None,
                'To Address': None
            })
        if sent_qty is not None:
            results.append({
                'Date Time': formatted_date,
                'Transaction Type': 'Send',
                'Deposit Quantity': None,
                'Deposit Token': None,
                'Send Quantity': sent_qty,
                'Send Token': sent_token,
                'Koinly ID': None,
                'Transaction Hash': None,
                'From Address': None,
                'To Address': None
            })
    elif tx_type == 'Exchange':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Exchange',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': sent_qty,
            'Send Token': sent_token,
            'Koinly ID': None,
            'Transaction Hash': None,
            'From Address': None,
            'To Address': None
        })
    elif tx_type == 'Buy':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Buy',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': sent_qty,
            'Send Token': sent_token,
            'Koinly ID': None,
            'Transaction Hash': None,
            'From Address': None,
            'To Address': None
        })
    elif tx_type == 'Sell':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Sell',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': sent_qty,
            'Send Token': sent_token,
            'Koinly ID': None,
            'Transaction Hash': None,
            'From Address': None,
            'To Address': None
        })
    elif tx_type == 'Send':
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Send',
            'Deposit Quantity': None,
            'Deposit Token': None,
            'Send Quantity': sent_qty,
            'Send Token': sent_token,
            'Koinly ID': None,
            'Transaction Hash': None,
            'From Address': None,
            'To Address': None
        })
    else: # Deposit
        results.append({
            'Date Time': formatted_date,
            'Transaction Type': 'Deposit',
            'Deposit Quantity': dep_qty,
            'Deposit Token': dep_token,
            'Send Quantity': None,
            'Send Token': None,
            'Koinly ID': None,
            'Transaction Hash': None,
            'From Address': None,
            'To Address': None
        })

    return results

def parse_cpa_api_client(client_dict):
    """
    Parses a single CPA client from the Koinly API JSON response.
    Returns a dict with keys: 'Name', 'Email', 'Added', 'Transaction Counts', 'id'.
    """
    client_id = client_dict.get('id') or client_dict.get('_id')
    
    # Try to find Name
    name = client_dict.get('name') or client_dict.get('client_name') or client_dict.get('full_name') or ''
    
    # Try to find Email
    email = client_dict.get('email') or client_dict.get('client_email') or ''
    
    # Try to find Added date/time (or created_at)
    added_raw = client_dict.get('created_at') or client_dict.get('added') or client_dict.get('date_added') or ''
    added = parse_date(str(added_raw)) if added_raw else ''
    
    # Try to find Transaction Counts
    tx_count = client_dict.get('transaction_count') or client_dict.get('transactions') or client_dict.get('tx_count') or 0
    
    return {
        'id': client_id,
        'Name': str(name).strip(),
        'Email': str(email).strip(),
        'Added': added,
        'Transaction Counts': tx_count
    }

def parse_cpa_dom_client(row_text):
    """
    Fallback parser for unstructured DOM text in CPA clients list.
    Returns a dict with keys: 'Name', 'Email', 'Added', 'Transaction Counts'.
    """
    row_text = row_text.replace('\n', ' ').strip()
    
    # 1. Look for an email pattern
    email_match = re.search(r'[\w\.-]+@[\w\.-]+\.\w+', row_text)
    email = email_match.group(0) if email_match else ''
    if email:
        row_text = row_text.replace(email, ' ')
        
    # 2. Look for transaction counts (e.g., "123 txns", "123 transactions", or just an isolated number)
    tx_count = 0
    tx_match = re.search(r'(\d+)\s*(?:txns|transactions|tx)', row_text, re.IGNORECASE)
    if tx_match:
        tx_count = int(tx_match.group(1))
        row_text = row_text.replace(tx_match.group(0), ' ')
    
    # 3. Look for "Added" text (e.g., "Added 2 days ago", "Added a month ago")
    added = ''
    added_match = re.search(r'(?:Added\s)?(a\s+month|\d+\s+(?:day|days|month|months|year|years))\s+ago', row_text, re.IGNORECASE)
    if added_match:
        added = added_match.group(0).replace('Added', '').strip()
        row_text = row_text.replace(added_match.group(0), ' ')
        
    # 4. Remove common junk text and weird bullet characters
    junk_patterns = [
        r'UNLICENSED', r'owned by client', r'Unassigned', r'client not invited', 
        r'Assigned to', r'Chirag Kotadiya', r'âˆ™', r'∙', r'·', r'Added', r'-'
    ]
    for junk in junk_patterns:
        row_text = re.sub(junk, ' ', row_text, flags=re.IGNORECASE)
        
    # 5. What's left might contain the Name
    # We can clean up multiple spaces
    name = re.sub(r'\s+', ' ', row_text).strip()
    
    return {
        'Name': name,
        'Email': email,
        'Added': added,
        'Transaction Counts': tx_count
    }
# ------------------------------------------------------------
# --- FROM exporter.py
# ------------------------------------------------------------


CSV_HEADERS = [
    'Date Time',
    'Transaction Type',
    'Deposit Quantity',
    'Deposit Token',
    'Send Quantity',
    'Send Token',
    'Koinly ID',
    'Transaction Hash',
    'From Address',
    'To Address'
]

CPA_CSV_HEADERS = [
    'Name',
    'Email',
    'Added',
    'Transaction Counts'
]

def get_row_hash(row):
    """
    Computes a deterministic hash for a transaction row to prevent duplicates.
    Prioritizes using the unique Koinly ID if available.
    """
    koinly_id = str(row.get('Koinly ID') or row.get('id') or '').strip()
    tx_type = str(row.get('Transaction Type') or '').strip()
    if koinly_id:
        # Include transaction type so split transfers (same ID but different type) are both kept
        hash_str = f"{koinly_id}|{tx_type}"
        return hashlib.sha256(hash_str.encode('utf-8')).hexdigest()
        
    # Normalize values for consistent fallback hashing
    dt = str(row.get('Date Time') or '').strip()
    dep_qty = str(row.get('Deposit Quantity') or '').strip()
    dep_tok = str(row.get('Deposit Token') or '').strip()
    send_qty = str(row.get('Send Quantity') or '').strip()
    send_tok = str(row.get('Send Token') or '').strip()
    
    hash_str = f"{dt}|{tx_type}|{dep_qty}|{dep_tok}|{send_qty}|{send_tok}"
    return hashlib.sha256(hash_str.encode('utf-8')).hexdigest()

def get_cpa_row_hash(row):
    """
    Computes a deterministic hash for a CPA client row to prevent duplicates.
    Prioritizes using ID if available, otherwise Email.
    """
    cpa_id = str(row.get('id') or '').strip()
    if cpa_id:
        return hashlib.sha256(cpa_id.encode('utf-8')).hexdigest()
        
    email = str(row.get('Email') or '').strip().lower()
    name = str(row.get('Name') or '').strip().lower()
    hash_str = f"{email}|{name}"
    return hashlib.sha256(hash_str.encode('utf-8')).hexdigest()

def load_existing_hashes(csv_path, is_cpa=False):
    """
    Reads the existing CSV and loads all transaction hashes.
    Useful for duplicate prevention across sessions.
    """
    hashes = set()
    if not os.path.exists(csv_path):
        return hashes
    
    try:
        with open(csv_path, mode='r', encoding='utf-8', newline='') as f:
            reader = csv.DictReader(f)
            # Verify columns match headers
            if not reader.fieldnames:
                return hashes
            for row in reader:
                if is_cpa:
                    hashes.add(get_cpa_row_hash(row))
                else:
                    hashes.add(get_row_hash(row))
    except Exception as e:
        print(f"Error loading existing hashes: {e}")
    
    return hashes

def initialize_csv(csv_path, force_new=False):
    """
    Initializes the CSV file. If force_new is True, overwrites existing CSV.
    Otherwise, creates it with headers if it doesn't exist.
    """
    if force_new or not os.path.exists(csv_path):
        try:
            with open(csv_path, mode='w', encoding='utf-8', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(CSV_HEADERS)
        except Exception as e:
            print(f"Error initializing CSV: {e}")

def initialize_cpa_csv(csv_path, force_new=False):
    """
    Initializes the CPA clients CSV file.
    """
    if force_new or not os.path.exists(csv_path):
        try:
            with open(csv_path, mode='w', encoding='utf-8', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(CPA_CSV_HEADERS)
        except Exception as e:
            print(f"Error initializing CPA CSV: {e}")

def append_rows_to_csv(csv_path, rows, existing_hashes):
    """
    Filters rows to exclude duplicates, writes them to the CSV,
    and updates the in-memory hash set.
    Returns the number of successfully written rows.
    """
    if not rows:
        return 0
    
    new_rows = []
    for r in rows:
        h = get_row_hash(r)
        if h not in existing_hashes:
            new_rows.append(r)
            existing_hashes.add(h)
            
    if not new_rows:
        return 0
    
    try:
        # Append mode
        with open(csv_path, mode='a', encoding='utf-8', newline='') as f:
            writer = csv.writer(f)
            for r in new_rows:
                writer.writerow([
                    r.get('Date Time'),
                    r.get('Transaction Type'),
                    r.get('Deposit Quantity') if r.get('Deposit Quantity') is not None else '',
                    r.get('Deposit Token') if r.get('Deposit Token') is not None else '',
                    r.get('Send Quantity') if r.get('Send Quantity') is not None else '',
                    r.get('Send Token') if r.get('Send Token') is not None else '',
                    r.get('Koinly ID') if r.get('Koinly ID') is not None else '',
                    r.get('Transaction Hash') if r.get('Transaction Hash') is not None else '',
                    r.get('From Address') if r.get('From Address') is not None else '',
                    r.get('To Address') if r.get('To Address') is not None else ''
                ])
        return len(new_rows)
    except Exception as e:
        print(f"Error appending rows to CSV: {e}")
        return 0

def append_cpa_clients_to_csv(csv_path, rows, existing_hashes):
    """
    Filters CPA client rows to exclude duplicates, writes them to the CSV,
    and updates the in-memory hash set.
    """
    if not rows:
        return 0
    
    new_rows = []
    for r in rows:
        h = get_cpa_row_hash(r)
        if h not in existing_hashes:
            new_rows.append(r)
            existing_hashes.add(h)
            
    if not new_rows:
        return 0
    
    try:
        with open(csv_path, mode='a', encoding='utf-8', newline='') as f:
            writer = csv.writer(f)
            for r in new_rows:
                writer.writerow([
                    r.get('Name') if r.get('Name') is not None else '',
                    r.get('Email') if r.get('Email') is not None else '',
                    r.get('Added') if r.get('Added') is not None else '',
                    r.get('Transaction Counts') if r.get('Transaction Counts') is not None else ''
                ])
        return len(new_rows)
    except Exception as e:
        print(f"Error appending CPA clients to CSV: {e}")
        return 0

# Resume State Management
RESUME_FILE = ".scraper_resume.json"

def save_resume_state(state_dict):
    """
    Saves the scraper's state so it can be resumed later.
    """
    try:
        with open(RESUME_FILE, 'w', encoding='utf-8') as f:
            json.dump(state_dict, f, indent=4)
    except Exception as e:
        print(f"Error saving resume state: {e}")

def load_resume_state():
    """
    Loads the scraper's state if it exists.
    """
    if not os.path.exists(RESUME_FILE):
        return None
    try:
        with open(RESUME_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"Error loading resume state: {e}")
        return None

def clear_resume_state():
    """
    Deletes the resume state file.
    """
    if os.path.exists(RESUME_FILE):
        try:
            os.remove(RESUME_FILE)
        except Exception as e:
            print(f"Error removing resume file: {e}")
# ------------------------------------------------------------
# --- FROM scraper.py
# ------------------------------------------------------------


class KoinlyScraper(threading.Thread):
    def __init__(self, url, scrape_target, user_data_dir, mode, date_filter_enabled, from_date_str, to_date_str, wallet_filter_name, save_screenshots, enable_resume, log_callback, progress_callback, status_callback, time_callback):
        super().__init__()
        self.url = url
        self.scrape_target = scrape_target
        self.user_data_dir = user_data_dir.strip() if user_data_dir else None
        self.mode = mode # 'session' or 'manual'
        
        self.date_filter_enabled = date_filter_enabled
        self.from_date = None
        self.to_date = None
        if date_filter_enabled:
            try:
                if from_date_str:
                    self.from_date = datetime.strptime(from_date_str.strip(), '%d/%m/%Y')
                if to_date_str:
                    self.to_date = datetime.strptime(to_date_str.strip(), '%d/%m/%Y')
            except Exception as e:
                log_callback(f"Error parsing date filter: {e}. Date filter disabled.")
                self.date_filter_enabled = False

        self.wallet_filter_name = wallet_filter_name.strip() if wallet_filter_name else None
        self.save_screenshots = save_screenshots
        self.enable_resume = enable_resume
        
        # Callbacks to update GUI
        self.log_callback = log_callback
        self.progress_callback = progress_callback
        self.status_callback = status_callback
        self.time_callback = time_callback
        
        # Thread control events
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.clear() # False = running
        self.continue_scraping_event = threading.Event()
        self.continue_scraping_event.clear()
        
        self.loop = None
        if self.scrape_target == 'clients':
            self.csv_path = "koinly_clients.csv"
        else:
            self.csv_path = "koinly_transactions.csv"
        
    def log(self, message):
        self.log_callback(message)
        
    def set_status(self, status):
        self.status_callback(status)
        
    def update_progress(self, current_page, transactions_scraped):
        self.progress_callback(current_page, transactions_scraped)

    def run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self.scrape())
        except Exception as e:
            self.log(f"Scraper error: {e}")
            self.set_status("Error")
        finally:
            self.loop.close()

    def pause(self):
        self.pause_event.set()
        self.set_status("Paused")
        self.log("Scraping paused.")

    def resume(self):
        self.pause_event.clear()
        self.set_status("Running")
        self.log("Scraping resumed.")

    def stop(self):
        self.stop_event.set()
        # In case we are paused, unpause so loop can exit
        self.pause_event.clear()
        self.continue_scraping_event.set()
        self.set_status("Stopped")
        self.log("Scraping stopped by user.")

    def signal_continue_scraping(self):
        self.continue_scraping_event.set()
        self.log("Continuing scraping after user action...")

    async def await_cloudflare_bypass(self, page):
        """
        Detects if Cloudflare challenge is present, and halts execution until it is bypassed.
        """
        while not self.stop_event.is_set():
            try:
                page_title = (await page.title()).lower()
                body_text = (await page.evaluate("() => document.body.innerText || ''")).lower()
            except Exception:
                await asyncio.sleep(1)
                continue
                
            is_cf = (
                "checking your browser" in page_title or 
                "just a moment" in page_title or
                "verifying you are human" in body_text or
                "verify you are human" in body_text or
                "challenge-platform" in page_title or
                await page.locator("#challenge-stage").count() > 0 or
                await page.locator("iframe[src*='cloudflare']").count() > 0
            )
            
            if not is_cf:
                break
                
            self.log("Cloudflare security check detected! Pausing scraper...")
            self.set_status("Awaiting CF Verification")
            self.log("Please complete the Cloudflare challenge in the browser window.")
            
            # Wait until title/url changes and is not Cloudflare
            self.continue_scraping_event.clear()
            while not self.continue_scraping_event.is_set() and not self.stop_event.is_set():
                try:
                    current_title = (await page.title()).lower()
                    current_body = (await page.evaluate("() => document.body.innerText || ''")).lower()
                except Exception:
                    await asyncio.sleep(1)
                    continue
                
                still_cf = (
                    "checking your browser" in current_title or 
                    "just a moment" in current_title or
                    "verifying you are human" in current_body or
                    "verify you are human" in current_body or
                    "challenge-platform" in current_title or
                    await page.locator("#challenge-stage").count() > 0 or
                    await page.locator("iframe[src*='cloudflare']").count() > 0
                )
                if not still_cf:
                    self.log("Cloudflare challenge resolved.")
                    break
                await asyncio.sleep(1)
                
            if self.stop_event.is_set():
                break
            self.set_status("Running")

    async def auto_scroll(self, page):
        """
        Scrolls the page to the bottom to trigger lazy loading of all transactions.
        """
        try:
            await page.evaluate('''async () => {
                await new Promise((resolve) => {
                    let totalHeight = 0;
                    let distance = 350;
                    let timer = setInterval(() => {
                        let scrollHeight = document.body.scrollHeight;
                        window.scrollBy(0, distance);
                        totalHeight += distance;

                        if (totalHeight >= scrollHeight - window.innerHeight || totalHeight > 25000) {
                            clearInterval(timer);
                            resolve();
                        }
                    }, 100);
                });
            }''')
            # Scroll back to top to ensure all elements are visible and pagination is stable
            await page.evaluate("window.scrollTo(0, 0)")
            await page.wait_for_timeout(800)
        except Exception as e:
            self.log(f"Auto-scroll warning: {e}")

    async def check_control_events(self):
        """
        Periodically checks for pause/stop events.
        """
        if self.stop_event.is_set():
            return False
            
        if self.pause_event.is_set():
            self.log("Waiting in paused state...")
            while self.pause_event.is_set() and not self.stop_event.is_set():
                await asyncio.sleep(0.5)
            if self.stop_event.is_set():
                return False
                
        return True

    async def scrape(self):
        self.log("Starting scraping engine...")
        self.set_status("Initializing")
        start_time = time.time()
        
        # Timer update task
        async def update_timer():
            while not self.stop_event.is_set():
                elapsed = int(time.time() - start_time)
                mins, secs = divmod(elapsed, 60)
                self.time_callback(f"{mins:02d}:{secs:02d}")
                await asyncio.sleep(1)

        timer_task = asyncio.create_task(update_timer())

        # Load existing hashes and resume state
        start_page = 1
        total_scraped = 0
        existing_hashes = set()
        
        if self.enable_resume:
            resume_state = load_resume_state()
            if resume_state:
                start_page = resume_state.get('last_page', 0) + 1
                total_scraped = resume_state.get('total_scraped', 0)
                self.log(f"Resuming from page {start_page}. Total scraped so far: {total_scraped}")
                existing_hashes = load_existing_hashes(self.csv_path, is_cpa=(self.scrape_target == 'clients'))
            else:
                self.log("No resume state found. Starting from page 1.")
                if self.scrape_target == 'clients':
                    initialize_cpa_csv(self.csv_path, force_new=True)
                else:
                    initialize_csv(self.csv_path, force_new=True)
        else:
            self.log("Starting new session. Overwriting existing CSV.")
            if self.scrape_target == 'clients':
                initialize_cpa_csv(self.csv_path, force_new=True)
            else:
                initialize_csv(self.csv_path, force_new=True)


        async with async_playwright() as p:
            browser_context = None
            page = None
            
            try:
                # Mode 1: Existing Chrome Profile Session
                if self.mode == 'session' and self.user_data_dir:
                    self.log(f"Launching Chrome using profile: {self.user_data_dir}")
                    # Validate folder path
                    if not os.path.exists(self.user_data_dir):
                        self.log(f"Error: User data folder does not exist: {self.user_data_dir}")
                        self.set_status("Error")
                        timer_task.cancel()
                        return
                    
                    try:
                        # Launch persistent context with stealth arguments to bypass Cloudflare Turnstile
                        browser_context = await p.chromium.launch_persistent_context(
                            self.user_data_dir,
                            headless=False,
                            args=[
                                '--disable-blink-features=AutomationControlled',
                                '--disable-extensions',
                                '--no-sandbox',
                                '--disable-setuid-sandbox'
                            ]
                        )
                        page = browser_context.pages[0] if browser_context.pages else await browser_context.new_page()
                    except Exception as e:
                        err_msg = str(e)
                        if "Executable doesn't exist" in err_msg or "playwright install" in err_msg or "executable" in err_msg.lower():
                            self.log("Playwright Chromium browser not found. Attempting to launch with system Google Chrome...")
                            try:
                                browser_context = await p.chromium.launch_persistent_context(
                                    self.user_data_dir,
                                    headless=False,
                                    channel="chrome",
                                    args=[
                                        '--disable-blink-features=AutomationControlled',
                                        '--disable-extensions',
                                        '--no-sandbox',
                                        '--disable-setuid-sandbox'
                                    ]
                                )
                                page = browser_context.pages[0] if browser_context.pages else await browser_context.new_page()
                            except Exception as e2:
                                self.log("Google Chrome not found. Attempting to launch with system Microsoft Edge...")
                                try:
                                    browser_context = await p.chromium.launch_persistent_context(
                                        self.user_data_dir,
                                        headless=False,
                                        channel="msedge",
                                        args=[
                                            '--disable-blink-features=AutomationControlled',
                                            '--disable-extensions',
                                            '--no-sandbox',
                                            '--disable-setuid-sandbox'
                                        ]
                                    )
                                    page = browser_context.pages[0] if browser_context.pages else await browser_context.new_page()
                                except Exception as e3:
                                    self.log(f"Error: No suitable browser found. Details: {e3}")
                                    self.set_status("Error")
                                    timer_task.cancel()
                                    return
                        else:
                            self.log(f"Error launching persistent context: {e}")
                            self.log("Ensure Chrome is completely closed and no other process is using this profile directory.")
                            self.set_status("Error")
                            timer_task.cancel()
                            return
                
                # Mode 2: Manual Login / Standard Launch
                else:
                    try:
                        self.log("Launching standard headful browser for manual login...")
                        # Launch with stealth arguments to bypass Cloudflare Turnstile
                        browser = await p.chromium.launch(
                            headless=False,
                            args=[
                                '--disable-blink-features=AutomationControlled',
                                '--no-sandbox',
                                '--disable-setuid-sandbox'
                            ]
                        )
                        browser_context = await browser.new_context()
                        page = await browser_context.new_page()
                    except Exception as e:
                        err_msg = str(e)
                        if "Executable doesn't exist" in err_msg or "playwright install" in err_msg or "executable" in err_msg.lower():
                            self.log("Playwright Chromium browser not found. Attempting to launch with system Google Chrome...")
                            try:
                                browser = await p.chromium.launch(
                                    headless=False,
                                    channel="chrome",
                                    args=[
                                        '--disable-blink-features=AutomationControlled',
                                        '--no-sandbox',
                                        '--disable-setuid-sandbox'
                                    ]
                                )
                                browser_context = await browser.new_context()
                                page = await browser_context.new_page()
                            except Exception as e2:
                                self.log("Google Chrome not found. Attempting to launch with system Microsoft Edge...")
                                try:
                                    browser = await p.chromium.launch(
                                        headless=False,
                                        channel="msedge",
                                        args=[
                                            '--disable-blink-features=AutomationControlled',
                                            '--no-sandbox',
                                            '--disable-setuid-sandbox'
                                        ]
                                    )
                                    browser_context = await browser.new_context()
                                    page = await browser_context.new_page()
                                except Exception as e3:
                                    self.log(f"Error: No suitable browser found. Details: {e3}")
                                    self.set_status("Error")
                                    timer_task.cancel()
                                    return
                        else:
                            self.log(f"Error launching browser: {e}")
                            self.set_status("Error")
                            timer_task.cancel()
                            return

                # Stealth injection to hide Playwright navigator.webdriver properties from Cloudflare
                await page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

                # Set up network interception for JSON API responses
                intercepted_txs = []
                
                async def on_response(response):
                    url = response.url
                    # Look for transaction or client API endpoints
                    if ("transactions" in url or "clients" in url or "cpa" in url) and response.request.method == "GET":
                        try:
                            # Verify if it is JSON
                            content_type = response.headers.get("content-type", "")
                            if "application/json" in content_type:
                                data = await response.json()
                                txs_list = []
                                if isinstance(data, list):
                                    txs_list = data
                                elif isinstance(data, dict):
                                    if "transactions" in data:
                                        txs_list = data["transactions"]
                                    elif "data" in data:
                                        txs_list = data["data"]
                                    elif "results" in data:
                                        txs_list = data["results"]
                                
                                if txs_list:
                                    intercepted_txs.append((url, txs_list))
                                    self.log(f"API Interceptor: Captured {len(txs_list)} items from API.")
                                    # Save a sample of the first captured response payload for debugging/auditing
                                    if not os.path.exists("koinly_api_sample.json"):
                                        try:
                                            sample_data = txs_list[:5]
                                            with open("koinly_api_sample.json", "w", encoding="utf-8") as sample_file:
                                                import json
                                                json.dump(sample_data, sample_file, indent=4)
                                            self.log("Diagnostic: Saved a sample of API response to 'koinly_api_sample.json'.")
                                        except Exception as e:
                                            self.log(f"Diagnostic Warning: Failed to save API sample: {e}")
                        except Exception:
                            pass

                page.on("response", on_response)

                # Construct page URL if we are resuming
                current_url = self.url
                if start_page > 1:
                    # Append or update page parameter in URL
                    if "page=" in current_url:
                        current_url = re.sub(r'page=\d+', f'page={start_page}', current_url)
                    else:
                        sep = '&' if '?' in current_url else '?'
                        current_url = f"{current_url}{sep}page={start_page}"

                self.log(f"Navigating to: {current_url}")
                await page.goto(current_url)
                await asyncio.sleep(2)

                # Check for Cloudflare bypass before checking login
                await self.await_cloudflare_bypass(page)

                # Check if we need manual login
                # We check if page has redirect or if it's on a login page
                
                # Wait for Login / Verification
                if "login" in page.url or "sign_in" in page.url or await page.locator("input[type='email']").count() > 0:
                    self.log("Login page detected. Waiting for user login...")
                    self.set_status("Awaiting Login")
                    
                    # Wait for user to navigate to transactions and click Continue
                    self.continue_scraping_event.clear()
                    while not self.continue_scraping_event.is_set() and not self.stop_event.is_set():
                        # Auto-check: did the user log in and reach the transactions/cpa page?
                        if "transactions" in page.url or "cpa" in page.url:
                            # Let's wait a bit to ensure the page starts rendering
                            await asyncio.sleep(3)
                            self.log("Auto-detected transaction page. Proceeding...")
                            break
                        await asyncio.sleep(1)
                        
                    if self.stop_event.is_set():
                        timer_task.cancel()
                        await browser_context.close()
                        return

                self.set_status("Running")
                current_page = start_page

                # Main Scrape Loop
                while not self.stop_event.is_set():
                    # Handle pause/stop
                    if not await self.check_control_events():
                        break

                    self.log(f"Processing Page {current_page}...")
                    
                    # 1. Wait for page stability
                    try:
                        # Wait for a brief moment to ensure elements render and network responses are received
                        await page.wait_for_load_state("load")
                        # Wait specifically for the transaction rows or table
                        await page.wait_for_timeout(2500)
                    except Exception as e:
                        self.log(f"Page load warning: {e}")

                    # 2. Check for Cloudflare / Security Check
                    await self.await_cloudflare_bypass(page)

                    # 3. Capture Screenshot
                    if self.save_screenshots:
                        ss_path = f"screenshot_page_{current_page}.png"
                        try:
                            await page.screenshot(path=ss_path)
                            self.log(f"Saved screenshot: {ss_path}")
                        except Exception as e:
                            self.log(f"Failed to capture screenshot: {e}")

                    # 4. Extract Wallet Name (only on page 1 or when found)
                    wallet_name = None
                    try:
                        # Attempt to find wallet name in UI headers (e.g. h1, h2, or custom selectors)
                        wallet_h1 = page.locator("h1")
                        if await wallet_h1.count() > 0:
                            h1_text = await wallet_h1.first.text_content()
                            if h1_text:
                                wallet_name = h1_text.replace("Transactions", "").replace("transactions", "").strip()
                                self.log(f"Captured Wallet Name from UI: '{wallet_name}'")
                    except Exception:
                        pass

                    # Diagnostics check: always dump Page 1 HTML to help debugging
                    if current_page == start_page:
                        try:
                            html_content = await page.content()
                            with open("koinly_page_debug.html", "w", encoding="utf-8") as debug_file:
                                debug_file.write(html_content)
                            self.log("Diagnostic: Saved Page 1 HTML to 'koinly_page_debug.html'")
                        except Exception:
                            pass

                    # Auto scroll to trigger lazy loading/virtual scroll rendering
                    self.log("Scrolling page to load all transactions...")
                    await self.auto_scroll(page)

                    # 5. Extract Transactions
                    scraped_rows = []
                    extraction_method = "API Intercept"
                    
                    # Method A: Use intercepted API JSON responses (Primary, 100% accurate)
                    page_txs = []
                    # Find any intercepted responses matching this page
                    # Typically the most recent intercepted response corresponds to the current page
                    if intercepted_txs:
                        # Get the last intercepted payload and consume it
                        url, raw_txs = intercepted_txs.pop()
                        # Consume other matched ones if any
                        intercepted_txs.clear() 
                        
                        for tx in raw_txs:
                            if self.scrape_target == 'clients':
                                parsed = parse_cpa_api_client(tx)
                                page_txs.append(parsed)
                            else:
                                parsed = parse_api_transaction(tx)
                                page_txs.extend(parsed)
                            
                    if page_txs:
                        scraped_rows = page_txs
                        self.log(f"Parsed {len(scraped_rows)} records from intercepted API JSON.")
                    else:
                        # Method B: Fallback to DOM parsing
                        extraction_method = "DOM Parsing"
                        self.log("No API payload intercepted. Falling back to DOM parsing...")
                        dom_texts = await self.scrape_dom_fallback(page)
                        for text in dom_texts:
                            if self.scrape_target == 'clients':
                                parsed = parse_cpa_dom_client(text)
                                scraped_rows.append(parsed)
                            else:
                                parsed = parse_dom_text_transaction(text)
                                scraped_rows.extend(parsed)
                        self.log(f"Parsed {len(scraped_rows)} records from DOM elements.")

                    # Diagnostics check: if no rows are scraped, dump HTML and text
                    if not scraped_rows:
                        self.log("Warning: No transactions found on current page. Creating diagnostic files...")
                        try:
                            html_content = await page.content()
                            with open("koinly_page_debug.html", "w", encoding="utf-8") as debug_file:
                                debug_file.write(html_content)
                            self.log("Diagnostic: Saved page HTML to 'koinly_page_debug.html'")
                            
                            visible_text = await page.evaluate("() => document.body.innerText")
                            with open("koinly_page_debug_text.txt", "w", encoding="utf-8") as debug_file:
                                debug_file.write(visible_text)
                            self.log("Diagnostic: Saved visible text to 'koinly_page_debug_text.txt'")
                        except Exception as e:
                            self.log(f"Failed to save diagnostic files: {e}")

                    # 6. Apply Date and Wallet Filters, write to CSV
                    valid_rows = []
                    stop_scraping_date_reached = False
                    
                    for row in scraped_rows:
                        # Wallet name filter (in case user wants to filter)
                        if self.wallet_filter_name and wallet_name:
                            if self.wallet_filter_name.lower() not in wallet_name.lower():
                                # Skip if wallet name doesn't match
                                continue
                        
                        # Date range filter
                        if self.date_filter_enabled:
                            tx_date_str = row.get('Date Time')
                            if tx_date_str:
                                try:
                                    tx_date = datetime.strptime(tx_date_str, '%d/%m/%Y %H:%M')
                                    
                                    # Since Koinly is reverse chronological (newest first):
                                    # If the transaction date is older than 'From Date', we can stop scraping!
                                    if self.from_date and tx_date < self.from_date:
                                        stop_scraping_date_reached = True
                                        self.log(f"Transaction date {tx_date_str} is older than From Date {self.from_date.strftime('%d/%m/%Y')}. Stopping scrape.")
                                        continue
                                        
                                    # If it is newer than 'To Date', skip it but continue scraping
                                    if self.to_date and tx_date > self.to_date:
                                        continue
                                        
                                except Exception:
                                    pass
                        
                        valid_rows.append(row)

                    # Append to CSV
                    if self.scrape_target == 'clients':
                        written = append_cpa_clients_to_csv(self.csv_path, valid_rows, existing_hashes)
                    else:
                        written = append_rows_to_csv(self.csv_path, valid_rows, existing_hashes)
                    total_scraped += written
                    self.log(f"Page {current_page}: Successfully exported {written} new records (Method: {extraction_method}).")
                    self.update_progress(current_page, total_scraped)

                    # Check if date limit reached
                    if stop_scraping_date_reached:
                        self.log("Scraping completed because From Date limit was reached.")
                        break

                    # 7. Pagination - Locate and Click "Next Page" using JS clicker
                    self.log("Locating and clicking Next page...")
                    clicked_next = await page.evaluate('''() => {
                        // 1. Search for typical next buttons/links
                        let elms = document.querySelectorAll('button, a, li, [role="button"]');
                        for (let el of elms) {
                            let text = (el.innerText || '').trim();
                            let aria = el.getAttribute('aria-label') || '';
                            let rel = el.getAttribute('rel') || '';
                            let className = (typeof el.className === 'string') ? el.className : '';
                            
                            if (
                                text === '>' || 
                                text.toLowerCase() === 'next' || 
                                text.toLowerCase() === 'next page' ||
                                aria.toLowerCase() === 'next' ||
                                aria.toLowerCase() === 'next page' ||
                                rel.toLowerCase() === 'next' ||
                                className.toLowerCase().includes('next')
                            ) {
                                // Check if disabled
                                let is_disabled = el.disabled || el.getAttribute('aria-disabled') === 'true' || className.includes('disabled');
                                if (!is_disabled) {
                                    el.click();
                                    return true;
                                }
                            }
                        }
                        
                        // 2. Fallback: find the last item in a pagination container
                        let paginations = document.querySelectorAll('.pagination, [class*="pagination"], nav');
                        for (let pag of paginations) {
                            let items = pag.querySelectorAll('button, a, li');
                            if (items.length > 2) {
                                let last = items[items.length - 1];
                                let text = (last.innerText || '').trim();
                                if (isNaN(text)) {
                                    let is_disabled = last.disabled || last.getAttribute('aria-disabled') === 'true' || last.className.includes('disabled');
                                    if (!is_disabled) {
                                        last.click();
                                        return true;
                                    }
                                }
                            }
                        }
                        return false;
                    }''')

                    if clicked_next:
                        # Clear intercepted transactions for the next page
                        intercepted_txs.clear()
                        current_page += 1
                        
                        # Save resume state
                        if self.enable_resume:
                            save_resume_state({
                                'last_page': current_page - 1,
                                'total_scraped': total_scraped,
                                'url': self.url,
                                'date_filter_enabled': self.date_filter_enabled,
                                'wallet_filter_name': self.wallet_filter_name
                            })
                    else:
                        self.log("No enabled 'Next Page' button found. Reached the end of pagination.")
                        # Clear resume state since we fully completed the scraping
                        clear_resume_state()
                        break

                self.set_status("Completed")
                self.log(f"Scraping finished. Total transactions exported: {total_scraped}")

            except Exception as e:
                self.log(f"Scraper encountered error: {e}")
                self.set_status("Error")
            finally:
                timer_task.cancel()
                if browser_context:
                    self.log("Closing browser context...")
                    await browser_context.close()

    async def scrape_dom_fallback(self, page):
        """
        DOM parsing fallback that queries elements using JS inside the page context.
        """
        try:
            js_script = '''(scrape_target) => {
                let rows = [];
                if (scrape_target === 'clients') {
                    // 1. Try typical table/grid elements
                    let items = document.querySelectorAll('tr, .client-row, .client-card, [role="row"]');
                    if (items.length < 2) {
                        // 2. Semantic fallback for clients: Find the smallest div containing "Added" and "transactions"
                        let divs = document.querySelectorAll('div');
                        for (let div of divs) {
                            let text = div.innerText || '';
                            let has_added = /Added/i.test(text);
                            let has_txns = /\\d+\\s*(txns|transactions|tx)/i.test(text);
                            
                            if (has_added && has_txns) {
                                let children = div.querySelectorAll('div');
                                let is_leaf_row = true;
                                for (let child of children) {
                                    let child_text = child.innerText || '';
                                    if (/Added/i.test(child_text) && /\\d+\\s*(txns|transactions|tx)/i.test(child_text) && child !== div) {
                                        is_leaf_row = false;
                                        break;
                                    }
                                }
                                if (is_leaf_row) {
                                    rows.push(text);
                                }
                            }
                        }
                    } else {
                        items.forEach(el => {
                            rows.push(el.innerText || '');
                        });
                    }
                    return rows;
                } else {
                    // Existing transaction fallback
                    let items = document.querySelectorAll('tr, [role="row"], .transaction-row, .tx-row, .transaction-item, .transaction-card');
                    if (items.length < 5) {
                        let divs = document.querySelectorAll('div');
                        for (let div of divs) {
                            let text = div.innerText || '';
                            let has_date = /\\d{1,2}\\s+[A-Za-z]{3,}\\s+\\d{4}|[A-Za-z]{3,}\\s+\\d{1,2},\\s+\\d{4}|\\d{4}-\\d{2}-\\d{2}/.test(text);
                            let has_type = /\\b(Deposit|Send|Withdrawal|Exchange|Trade|Buy|Sell|Transfer)\\b/i.test(text);
                            let has_amount = /\\b\\d+\\.?\\d*\\s+[A-Z0-9-]{2,}\\b|\\$\\d+|\\€\\d+|\\£\\d+/.test(text);
                            
                            if (has_date && has_type && has_amount) {
                                let children = div.querySelectorAll('div');
                                let is_leaf = true;
                                for (let child of children) {
                                    let child_text = child.innerText || '';
                                    let c_date = /\\d{1,2}\\s+[A-Za-z]{3,}\\s+\\d{4}|[A-Za-z]{3,}\\s+\\d{1,2},\\s+\\d{4}/.test(child_text);
                                    let c_type = /\\b(Deposit|Send|Withdrawal|Exchange|Trade|Buy|Sell|Transfer)\\b/i.test(child_text);
                                    if (c_date && c_type && child !== div) {
                                        is_leaf = false;
                                        break;
                                    }
                                }
                                if (is_leaf) {
                                    rows.push(text);
                                }
                            }
                        }
                    } else {
                        items.forEach(el => {
                            rows.push(el.innerText || '');
                        });
                    }
                    return rows;
                }
            }'''
            elements_text = await page.evaluate(js_script, self.scrape_target)
            return elements_text
        except Exception as e:
            self.log(f"DOM fallback extraction error: {e}")
            return []
# ------------------------------------------------------------
# --- FROM main.py
# ------------------------------------------------------------


# Setup Playwright browser path environment variable.
# For PyInstaller builds, we check if the browser was bundled inside the package.
# Otherwise, we default to the global user directories.
if getattr(sys, 'frozen', False):
    # Running inside PyInstaller bundle
    bundled_path = os.path.join(sys._MEIPASS, "playwright", "driver", "package", ".local-browsers")
    if os.path.exists(bundled_path):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = bundled_path
    else:
        # Fallback to local user appdata directory if not bundled
        if platform.system() == "Windows":
            local_appdata = os.environ.get("LOCALAPPDATA")
            if local_appdata:
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(local_appdata, "ms-playwright")
        elif platform.system() == "Darwin":
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.expanduser("~/Library/Caches/ms-playwright")
        else:
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.expanduser("~/.cache/ms-playwright")
else:
    # Running in normal development environment
    if platform.system() == "Windows":
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(local_appdata, "ms-playwright")
    elif platform.system() == "Darwin":
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.expanduser("~/Library/Caches/ms-playwright")
    else:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.expanduser("~/.cache/ms-playwright")

# Import CustomTkinter with standard tkinter fallback
try:
    import customtkinter as ctk
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    HAS_CTK = True
except ImportError:
    HAS_CTK = False


# Main GUI class
class KoinlyApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Koinly Transaction Feed Scraper")
        
        # Window size and positioning
        self.width = 850
        self.height = 750
        self.root.geometry(f"{self.width}x{self.height}")
        self.root.minsize(800, 700)
        
        # Scraper instance holder
        self.scraper = None
        
        # Initialize variables
        self.scrape_target_var = tk.StringVar(value="transactions")
        self.url_var = tk.StringVar(value="https://app.koinly.io/p/transactions?order=date_reverse&perPage=100")
        self.mode_var = tk.StringVar(value="manual")
        self.user_data_dir_var = tk.StringVar(value="")
        self.date_filter_var = tk.BooleanVar(value=False)
        self.from_date_var = tk.StringVar(value="")
        self.to_date_var = tk.StringVar(value="")
        self.wallet_filter_var = tk.StringVar(value="")
        self.screenshots_var = tk.BooleanVar(value=False)
        self.resume_var = tk.BooleanVar(value=True)
        
        self.build_ui()
        self.toggle_mode_inputs()
        self.toggle_date_inputs()
        self.log("App initialized. Select scraping options and click Start.")

    def build_ui(self):
        if HAS_CTK:
            self.build_ctk_ui()
        else:
            self.build_tkinter_ui()

    def build_ctk_ui(self):
        # Configure grid
        self.root.grid_columnconfigure(0, weight=1)
        self.root.grid_rowconfigure(0, weight=1)
        
        # Main container frame
        main_frame = ctk.CTkFrame(self.root, corner_radius=15)
        main_frame.grid(row=0, column=0, sticky="nsew", padx=15, pady=15)
        main_frame.grid_columnconfigure(0, weight=1)
        main_frame.grid_rowconfigure(3, weight=1) # Log area takes remaining vertical space
        
        # --- TITLE ---
        title_label = ctk.CTkLabel(main_frame, text="Koinly Transactions Feed Scraper", font=ctk.CTkFont(size=22, weight="bold"))
        title_label.grid(row=0, column=0, columnspan=2, pady=(15, 10))
        
        # --- INPUT PANELS (Split into Left & Right) ---
        inputs_container = ctk.CTkFrame(main_frame, fg_color="transparent")
        inputs_container.grid(row=1, column=0, sticky="ew", padx=15, pady=5)
        inputs_container.grid_columnconfigure(0, weight=1)
        inputs_container.grid_columnconfigure(1, weight=1)
        
        # Left Panel (URL, Mode, User Data Folder)
        left_panel = ctk.CTkFrame(inputs_container, corner_radius=10)
        left_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 10), pady=5)
        left_panel.grid_columnconfigure(0, weight=1)
        
        target_label = ctk.CTkLabel(left_panel, text="Scrape Target", font=ctk.CTkFont(size=12, weight="bold"))
        target_label.grid(row=0, column=0, sticky="w", padx=10, pady=(10, 0))
        target_options_frame = ctk.CTkFrame(left_panel, fg_color="transparent")
        target_options_frame.grid(row=1, column=0, sticky="w", padx=10, pady=(5, 10))
        
        self.target_tx_rb = ctk.CTkRadioButton(target_options_frame, text="Transactions", value="transactions", variable=self.scrape_target_var, command=self.on_target_change)
        self.target_tx_rb.grid(row=0, column=0, padx=(0, 15))
        self.target_cpa_rb = ctk.CTkRadioButton(target_options_frame, text="CPA Clients", value="clients", variable=self.scrape_target_var, command=self.on_target_change)
        self.target_cpa_rb.grid(row=0, column=1)
        
        url_label = ctk.CTkLabel(left_panel, text="Koinly URL", font=ctk.CTkFont(size=12, weight="bold"))
        url_label.grid(row=2, column=0, sticky="w", padx=10, pady=(0, 0))
        self.url_entry = ctk.CTkEntry(left_panel, textvariable=self.url_var, placeholder_text="https://app.koinly.io/...", height=30)
        self.url_entry.grid(row=3, column=0, sticky="ew", padx=10, pady=(5, 10))
        
        mode_label = ctk.CTkLabel(left_panel, text="Authentication Mode", font=ctk.CTkFont(size=12, weight="bold"))
        mode_label.grid(row=4, column=0, sticky="w", padx=10, pady=(0, 0))
        mode_options_frame = ctk.CTkFrame(left_panel, fg_color="transparent")
        mode_options_frame.grid(row=5, column=0, sticky="w", padx=10, pady=(5, 10))
        
        self.mode_manual_rb = ctk.CTkRadioButton(mode_options_frame, text="Manual Login / Check", value="manual", variable=self.mode_var, command=self.toggle_mode_inputs)
        self.mode_manual_rb.grid(row=0, column=0, padx=(0, 15))
        self.mode_session_rb = ctk.CTkRadioButton(mode_options_frame, text="Existing Chrome Session", value="session", variable=self.mode_var, command=self.toggle_mode_inputs)
        self.mode_session_rb.grid(row=0, column=1)
        
        # Chrome User Data folder picker
        self.folder_label = ctk.CTkLabel(left_panel, text="Chrome User Data Folder", font=ctk.CTkFont(size=12, weight="bold"))
        self.folder_label.grid(row=6, column=0, sticky="w", padx=10, pady=(0, 0))
        
        folder_picker_frame = ctk.CTkFrame(left_panel, fg_color="transparent")
        folder_picker_frame.grid(row=7, column=0, sticky="ew", padx=10, pady=(5, 10))
        folder_picker_frame.grid_columnconfigure(0, weight=1)
        
        self.folder_entry = ctk.CTkEntry(folder_picker_frame, textvariable=self.user_data_dir_var, placeholder_text="Click Browse to select profile folder...", height=30)
        self.folder_entry.grid(row=0, column=0, sticky="ew")
        
        self.folder_btn = ctk.CTkButton(folder_picker_frame, text="Browse", width=70, command=self.browse_chrome_profile)
        self.folder_btn.grid(row=0, column=1, padx=(10, 0))
        
        # Right Panel (Filters, Screenshots, Resume)
        right_panel = ctk.CTkFrame(inputs_container, corner_radius=10)
        right_panel.grid(row=0, column=1, sticky="nsew", padx=(10, 0), pady=5)
        right_panel.grid_columnconfigure(0, weight=1)
        right_panel.grid_columnconfigure(1, weight=1)
        
        date_filter_label = ctk.CTkLabel(right_panel, text="Date Filtering", font=ctk.CTkFont(size=12, weight="bold"))
        date_filter_label.grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(10, 0))
        
        self.date_filter_cb = ctk.CTkCheckBox(right_panel, text="Filter by Date", variable=self.date_filter_var, command=self.toggle_date_inputs)
        self.date_filter_cb.grid(row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(5, 10))
        
        self.from_date_label = ctk.CTkLabel(right_panel, text="From (DD/MM/YYYY)")
        self.from_date_label.grid(row=2, column=0, sticky="w", padx=10)
        self.from_date_entry = ctk.CTkEntry(right_panel, textvariable=self.from_date_var, placeholder_text="01/01/2021", height=30)
        self.from_date_entry.grid(row=3, column=0, sticky="ew", padx=(10, 5), pady=(5, 10))
        
        self.to_date_label = ctk.CTkLabel(right_panel, text="To (DD/MM/YYYY)")
        self.to_date_label.grid(row=2, column=1, sticky="w", padx=10)
        self.to_date_entry = ctk.CTkEntry(right_panel, textvariable=self.to_date_var, placeholder_text="31/12/2021", height=30)
        self.to_date_entry.grid(row=3, column=1, sticky="ew", padx=(5, 10), pady=(5, 10))
        
        # Wallet name filter & options
        options_label = ctk.CTkLabel(right_panel, text="Scraper Settings", font=ctk.CTkFont(size=12, weight="bold"))
        options_label.grid(row=4, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 0))
        
        options_row_frame = ctk.CTkFrame(right_panel, fg_color="transparent")
        options_row_frame.grid(row=5, column=0, columnspan=2, sticky="ew", padx=10, pady=(5, 10))
        
        self.screenshot_cb = ctk.CTkCheckBox(options_row_frame, text="Screenshots", variable=self.screenshots_var)
        self.screenshot_cb.grid(row=0, column=0, padx=(0, 20))
        self.resume_cb = ctk.CTkCheckBox(options_row_frame, text="Resume Interrupted Scrape", variable=self.resume_var)
        self.resume_cb.grid(row=0, column=1)

        # --- CONTROLS PANEL ---
        controls_frame = ctk.CTkFrame(main_frame, corner_radius=10, fg_color="transparent")
        controls_frame.grid(row=2, column=0, sticky="ew", padx=15, pady=5)
        controls_frame.grid_columnconfigure((0,1,2,3,4), weight=1)
        
        self.start_btn = ctk.CTkButton(controls_frame, text="Start Scraping", fg_color="#2ecc71", hover_color="#27ae60", font=ctk.CTkFont(weight="bold"), command=self.start_scraping)
        self.start_btn.grid(row=0, column=0, padx=5, pady=5, sticky="ew")
        
        self.pause_btn = ctk.CTkButton(controls_frame, text="Pause", fg_color="#f1c40f", hover_color="#f39c12", text_color="black", font=ctk.CTkFont(weight="bold"), command=self.pause_scraping, state="disabled")
        self.pause_btn.grid(row=0, column=1, padx=5, pady=5, sticky="ew")
        
        self.resume_btn = ctk.CTkButton(controls_frame, text="Resume", fg_color="#3498db", hover_color="#2980b9", font=ctk.CTkFont(weight="bold"), command=self.resume_scraping, state="disabled")
        self.resume_btn.grid(row=0, column=2, padx=5, pady=5, sticky="ew")
        
        self.stop_btn = ctk.CTkButton(controls_frame, text="Stop", fg_color="#e74c3c", hover_color="#c0392b", font=ctk.CTkFont(weight="bold"), command=self.stop_scraping, state="disabled")
        self.stop_btn.grid(row=0, column=3, padx=5, pady=5, sticky="ew")

        self.continue_btn = ctk.CTkButton(controls_frame, text="Continue Scraping", fg_color="#9b59b6", hover_color="#8e44ad", font=ctk.CTkFont(weight="bold"), command=self.continue_scraping, state="disabled")
        self.continue_btn.grid(row=0, column=4, padx=5, pady=5, sticky="ew")

        # --- PROGRESS WINDOW ---
        progress_frame = ctk.CTkFrame(main_frame, corner_radius=10)
        progress_frame.grid(row=3, column=0, sticky="ew", padx=15, pady=5)
        progress_frame.grid_columnconfigure((0,1,2,3), weight=1)
        
        self.status_lbl = ctk.CTkLabel(progress_frame, text="Status: IDLE", font=ctk.CTkFont(weight="bold"))
        self.status_lbl.grid(row=0, column=0, padx=15, pady=10, sticky="w")
        
        self.page_lbl = ctk.CTkLabel(progress_frame, text="Current Page: -")
        self.page_lbl.grid(row=0, column=1, padx=15, pady=10, sticky="w")
        
        self.scraped_lbl = ctk.CTkLabel(progress_frame, text="Scraped Count: 0")
        self.scraped_lbl.grid(row=0, column=2, padx=15, pady=10, sticky="w")
        
        self.timer_lbl = ctk.CTkLabel(progress_frame, text="Time Elapsed: 00:00")
        self.timer_lbl.grid(row=0, column=3, padx=15, pady=10, sticky="w")
        
        # --- LOG CONSOLE ---
        log_frame = ctk.CTkFrame(main_frame, corner_radius=10)
        log_frame.grid(row=4, column=0, sticky="nsew", padx=15, pady=(5, 15))
        log_frame.grid_columnconfigure(0, weight=1)
        log_frame.grid_rowconfigure(1, weight=1)
        
        console_title = ctk.CTkLabel(log_frame, text="Activity Logs", font=ctk.CTkFont(size=12, weight="bold"))
        console_title.grid(row=0, column=0, sticky="w", padx=15, pady=(5, 0))
        
        self.console = ctk.CTkTextbox(log_frame, state="disabled", font=ctk.CTkFont(family="Consolas", size=11))
        self.console.grid(row=1, column=0, sticky="nsew", padx=10, pady=10)

    def build_tkinter_ui(self):
        # Fallback tkinter UI (simpler visual elements but same actions)
        self.root.config(bg="#1E1E1E")
        main_frame = tk.Frame(self.root, bg="#1E1E1E")
        main_frame.pack(fill="both", expand=True, padx=15, pady=15)
        
        title_label = tk.Label(main_frame, text="Koinly Transactions Feed Scraper", font=("Helvetica", 18, "bold"), fg="white", bg="#1E1E1E")
        title_label.pack(pady=10)
        
        # Left Panel Configuration
        inputs_frame = tk.Frame(main_frame, bg="#1E1E1E")
        inputs_frame.pack(fill="x", pady=5)
        
        tk.Label(inputs_frame, text="Scrape Target:", font=("Helvetica", 10, "bold"), fg="white", bg="#1E1E1E").pack(anchor="w")
        target_frame = tk.Frame(inputs_frame, bg="#1E1E1E")
        target_frame.pack(fill="x", pady=2)
        
        self.target_tx_rb = tk.Radiobutton(target_frame, text="Transactions", value="transactions", variable=self.scrape_target_var, command=self.on_target_change, bg="#1E1E1E", fg="white", selectcolor="#1E1E1E")
        self.target_tx_rb.pack(side="left", padx=10)
        
        self.target_cpa_rb = tk.Radiobutton(target_frame, text="CPA Clients", value="clients", variable=self.scrape_target_var, command=self.on_target_change, bg="#1E1E1E", fg="white", selectcolor="#1E1E1E")
        self.target_cpa_rb.pack(side="left")
        
        tk.Label(inputs_frame, text="Koinly URL:", font=("Helvetica", 10, "bold"), fg="white", bg="#1E1E1E").pack(anchor="w", pady=(5,0))
        self.url_entry = tk.Entry(inputs_frame, textvariable=self.url_var, font=("Helvetica", 10), bg="#2D2D2D", fg="white", insertbackground="white")
        self.url_entry.pack(fill="x", pady=(2, 8))
        
        mode_frame = tk.Frame(inputs_frame, bg="#1E1E1E")
        mode_frame.pack(fill="x", pady=5)
        tk.Label(mode_frame, text="Auth Mode:", font=("Helvetica", 10, "bold"), fg="white", bg="#1E1E1E").pack(side="left")
        
        self.mode_manual_rb = tk.Radiobutton(mode_frame, text="Manual Login Check", value="manual", variable=self.mode_var, command=self.toggle_mode_inputs, bg="#1E1E1E", fg="white", selectcolor="#1E1E1E")
        self.mode_manual_rb.pack(side="left", padx=10)
        
        self.mode_session_rb = tk.Radiobutton(mode_frame, text="Existing Chrome Session", value="session", variable=self.mode_var, command=self.toggle_mode_inputs, bg="#1E1E1E", fg="white", selectcolor="#1E1E1E")
        self.mode_session_rb.pack(side="left")
        
        folder_picker_frame = tk.Frame(inputs_frame, bg="#1E1E1E")
        folder_picker_frame.pack(fill="x", pady=5)
        self.folder_label = tk.Label(folder_picker_frame, text="Chrome User Folder:", font=("Helvetica", 10, "bold"), fg="white", bg="#1E1E1E")
        self.folder_label.pack(side="left")
        self.folder_entry = tk.Entry(folder_picker_frame, textvariable=self.user_data_dir_var, bg="#2D2D2D", fg="white", insertbackground="white")
        self.folder_entry.pack(side="left", fill="x", expand=True, padx=5)
        self.folder_btn = tk.Button(folder_picker_frame, text="Browse", command=self.browse_chrome_profile, bg="#444444", fg="white")
        self.folder_btn.pack(side="left")

        # Controls
        ctrls_frame = tk.Frame(main_frame, bg="#1E1E1E")
        ctrls_frame.pack(fill="x", pady=10)
        
        self.start_btn = tk.Button(ctrls_frame, text="Start Scraping", command=self.start_scraping, bg="#2ecc71", fg="white", font=("Helvetica", 10, "bold"), width=15)
        self.start_btn.pack(side="left", padx=5)
        
        self.pause_btn = tk.Button(ctrls_frame, text="Pause", command=self.pause_scraping, bg="#f1c40f", fg="black", font=("Helvetica", 10, "bold"), state="disabled", width=10)
        self.pause_btn.pack(side="left", padx=5)
        
        self.resume_btn = tk.Button(ctrls_frame, text="Resume", command=self.resume_scraping, bg="#3498db", fg="white", font=("Helvetica", 10, "bold"), state="disabled", width=10)
        self.resume_btn.pack(side="left", padx=5)
        
        self.stop_btn = tk.Button(ctrls_frame, text="Stop", command=self.stop_scraping, bg="#e74c3c", fg="white", font=("Helvetica", 10, "bold"), state="disabled", width=10)
        self.stop_btn.pack(side="left", padx=5)

        self.continue_btn = tk.Button(ctrls_frame, text="Continue", command=self.continue_scraping, bg="#9b59b6", fg="white", font=("Helvetica", 10, "bold"), state="disabled", width=10)
        self.continue_btn.pack(side="left", padx=5)

        # Progress
        prog_frame = tk.Frame(main_frame, bg="#2D2D2D", padx=10, pady=10)
        prog_frame.pack(fill="x", pady=5)
        
        self.status_lbl = tk.Label(prog_frame, text="Status: IDLE", fg="white", bg="#2D2D2D", font=("Helvetica", 10, "bold"))
        self.status_lbl.pack(side="left", padx=10)
        
        self.page_lbl = tk.Label(prog_frame, text="Page: -", fg="white", bg="#2D2D2D")
        self.page_lbl.pack(side="left", padx=10)
        
        self.scraped_lbl = tk.Label(prog_frame, text="Scraped: 0", fg="white", bg="#2D2D2D")
        self.scraped_lbl.pack(side="left", padx=10)
        
        self.timer_lbl = tk.Label(prog_frame, text="Time: 00:00", fg="white", bg="#2D2D2D")
        self.timer_lbl.pack(side="left", padx=10)

        # Log Text Box
        self.console = tk.Text(main_frame, bg="#111111", fg="#00FF00", font=("Consolas", 10))
        self.console.pack(fill="both", expand=True, pady=10)
        self.console.configure(state="disabled")

    def on_target_change(self):
        target = self.scrape_target_var.get()
        if target == "clients":
            if "transactions" in self.url_var.get() or self.url_var.get().strip() == "":
                self.url_var.set("https://app.koinly.io/cpa?page=1")
        elif target == "transactions":
            if "cpa" in self.url_var.get() or self.url_var.get().strip() == "":
                self.url_var.set("https://app.koinly.io/p/transactions?order=date_reverse&perPage=100")

    def toggle_mode_inputs(self):
        """
        Enables or disables directory inputs based on auth mode selected.
        """
        mode = self.mode_var.get()
        if mode == "session":
            if HAS_CTK:
                self.folder_entry.configure(state="normal")
                self.folder_btn.configure(state="normal")
            else:
                self.folder_entry.config(state="normal")
                self.folder_btn.config(state="normal")
        else:
            if HAS_CTK:
                self.folder_entry.configure(state="disabled")
                self.folder_btn.configure(state="disabled")
            else:
                self.folder_entry.config(state="disabled")
                self.folder_btn.config(state="disabled")

    def toggle_date_inputs(self):
        """
        Enables or disables date entries based on date filter checkbox state.
        """
        enabled = self.date_filter_var.get()
        state = "normal" if enabled else "disabled"
        
        if HAS_CTK:
            self.from_date_entry.configure(state=state)
            self.to_date_entry.configure(state=state)
        else:
            self.from_date_entry.config(state=state)
            self.to_date_entry.config(state=state)

    def browse_chrome_profile(self):
        folder = filedialog.askdirectory(title="Select Chrome User Data Folder")
        if folder:
            # Replace forward slashes with backward slashes for Windows consistency
            folder = folder.replace('/', '\\')
            self.user_data_dir_var.set(folder)
            self.log(f"Selected Chrome User Data Folder: {folder}")

    def log(self, message):
        """
        Appends message to activity log console.
        """
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted_message = f"[{timestamp}] {message}\n"
        
        self.console.configure(state="normal")
        self.console.insert("end", formatted_message)
        self.console.see("end")
        self.console.configure(state="disabled")

    def set_gui_status(self, status):
        self.status_lbl.configure(text=f"Status: {status.upper()}")
        
        # Dynamically highlight status changes
        if status.lower() == "completed":
            self.status_lbl.configure(text_color="#2ecc71")
        elif status.lower() == "error":
            self.status_lbl.configure(text_color="#e74c3c")
        elif "awaiting" in status.lower():
            self.status_lbl.configure(text_color="#9b59b6")
            # Highlight Continue Scraping button
            self.continue_btn.configure(state="normal")
        else:
            self.status_lbl.configure(text_color="white")

    def update_gui_progress(self, page, count):
        self.page_lbl.configure(text=f"Current Page: {page}")
        self.scraped_lbl.configure(text=f"Scraped Count: {count}")

    def update_gui_time(self, elapsed_str):
        self.timer_lbl.configure(text=f"Time Elapsed: {elapsed_str}")

    def start_scraping(self):
        # 1. Inputs validation
        url = self.url_var.get().strip()
        if not url:
            messagebox.showerror("Validation Error", "Please provide a valid Koinly URL.")
            return

        mode = self.mode_var.get()
        user_data_dir = self.user_data_dir_var.get().strip()
        if mode == "session" and not user_data_dir:
            messagebox.showerror("Validation Error", "Please select a Chrome User Data Folder for session mode.")
            return

        # Date validation
        from_str = self.from_date_var.get().strip()
        to_str = self.to_date_var.get().strip()
        if self.date_filter_var.get():
            try:
                if from_str:
                    datetime.strptime(from_str, '%d/%m/%Y')
                if to_str:
                    datetime.strptime(to_str, '%d/%m/%Y')
            except ValueError:
                messagebox.showerror("Validation Error", "Dates must be in DD/MM/YYYY format.")
                return

        # 2. Lock UI controls
        self.start_btn.configure(state="disabled")
        self.pause_btn.configure(state="normal")
        self.stop_btn.configure(state="normal")
        self.continue_btn.configure(state="disabled")
        
        # 3. Create and launch scraper thread
        self.scraper = KoinlyScraper(
            url=url,
            scrape_target=self.scrape_target_var.get(),
            user_data_dir=user_data_dir,
            mode=mode,
            date_filter_enabled=self.date_filter_var.get(),
            from_date_str=from_str,
            to_date_str=to_str,
            wallet_filter_name=self.wallet_filter_var.get(),
            save_screenshots=self.screenshots_var.get(),
            enable_resume=self.resume_var.get(),
            log_callback=self.log,
            progress_callback=self.update_gui_progress,
            status_callback=self.set_gui_status,
            time_callback=self.update_gui_time
        )
        
        self.scraper.start()
        
        # 4. Start polling loop to check scraper status
        self.root.after(100, self.poll_scraper_state)

    def pause_scraping(self):
        if self.scraper and self.scraper.is_alive():
            self.scraper.pause()
            self.pause_btn.configure(state="disabled")
            self.resume_btn.configure(state="normal")

    def resume_scraping(self):
        if self.scraper and self.scraper.is_alive():
            self.scraper.resume()
            self.resume_btn.configure(state="disabled")
            self.pause_btn.configure(state="normal")

    def stop_scraping(self):
        if self.scraper and self.scraper.is_alive():
            self.scraper.stop()
            self.stop_btn.configure(state="disabled")
            self.pause_btn.configure(state="disabled")
            self.resume_btn.configure(state="disabled")
            self.continue_btn.configure(state="disabled")

    def continue_scraping(self):
        """
        Manually triggers continuing scraping if scraper is waiting for login or CF bypass.
        """
        if self.scraper and self.scraper.is_alive():
            self.scraper.signal_continue_scraping()
            self.continue_btn.configure(state="disabled")

    def poll_scraper_state(self):
        """
        Periodically checks the background scraper thread.
        If completed, restores GUI controls.
        """
        if self.scraper and not self.scraper.is_alive():
            # Scraper finished or crashed
            self.start_btn.configure(state="normal")
            self.pause_btn.configure(state="disabled")
            self.resume_btn.configure(state="disabled")
            self.stop_btn.configure(state="disabled")
            self.continue_btn.configure(state="disabled")
            
            # Show completed alert if completed successfully
            status = self.status_lbl.cget("text")
            if "COMPLETED" in status:
                filename = 'koinly_clients.csv' if self.scrape_target_var.get() == 'clients' else 'koinly_transactions.csv'
                messagebox.showinfo("Success", f"Scraping successfully completed! File saved to '{filename}'.")
            elif "ERROR" in status:
                messagebox.showerror("Error", "Scraping halted due to an unexpected error. Check logs for details.")
            elif "STOPPED" in status:
                messagebox.showinfo("Stopped", "Scraping successfully stopped. Intermediary transactions saved to CSV.")
            
            self.scraper = None
        else:
            # Re-schedule poll
            self.root.after(200, self.poll_scraper_state)

if __name__ == "__main__":
    # Workaround for CustomTkinter on Windows high-DPI screens
    if HAS_CTK:
        ctk.set_appearance_mode("dark")
    
    root = ctk.CTk() if HAS_CTK else tk.Tk()
    app = KoinlyApp(root)
    root.mainloop()
