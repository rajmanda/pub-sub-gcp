import functions_framework
import os
import PyPDF2 # You'll need to add this to requirements.txt
from google.cloud import storage
from google.cloud import secretmanager
import google.generativeai as genai
import json
import io
import base64

# Initialize Google Cloud clients
storage_client = storage.Client()
secret_client = secretmanager.SecretManagerServiceClient()
# Vertex AI client is initialized within the function to allow for region specification

import requests

def get_project_id_from_metadata():
    metadata_url = "http://metadata.google.internal/computeMetadata/v1/project/project-id"
    headers = {"Metadata-Flavor": "Google"}
    try:
        response = requests.get(metadata_url, headers=headers, timeout=2)
        if response.status_code == 200:
            return response.text
        else:
            print(f"Failed to get project ID from metadata server: {response.status_code}")
            return None
    except Exception as e:
        print(f"Error accessing metadata server: {e}")
        return None

PROJECT_ID = get_project_id_from_metadata()
LOCATION = 'us-east4'  # US East (Northern Virginia) region for Vertex AI

def get_secret(secret_id, version_id="latest"):
    """Accesses a secret version from Google Secret Manager."""
    if not PROJECT_ID:
        print("PROJECT_ID is NOT SET !!! ")
        raise ValueError("GCP_PROJECT environment variable not set. It's required to access secrets.")
    name = f"projects/{PROJECT_ID}/secrets/{secret_id}/versions/{version_id}"
    response = secret_client.access_secret_version(request={"name": name})
    return response.payload.data.decode("UTF-8")

try:
    GENAI_API_KEY = get_secret("GOOGLE_GENAI_API_KEY")
    genai.configure(api_key=GENAI_API_KEY)
except Exception as e:
    raise RuntimeError(f"Failed to retrieve GOOGLE_GENAI_API_KEY from Secret Manager: {e}")

@functions_framework.cloud_event
def process_pdf(cloud_event):
    data = cloud_event.data

    # Log the raw event data for debugging
    print("Received raw event:", cloud_event)

    # Ensure the event contains the 'message' field
    if 'message' not in data or 'data' not in data['message']:
        print("Invalid Cloud Storage event data. Missing 'message' or 'data' field.")
        print("Event data:", data)  # Log the event data for debugging
        return

    try:
        # Decode the base64-encoded 'data' field
        message_data = base64.b64decode(data['message']['data']).decode('utf-8')
        message_json = json.loads(message_data)
        print("Decoded message data:", message_json)

        # Extract bucket and file name
        if 'bucket' not in message_json or 'name' not in message_json:
            print("Invalid decoded message data. Missing 'bucket' or 'name' field.")
            return

        bucket_name = message_json['bucket']
        file_name = message_json['name']

        # Only process PDF files
        if not file_name.lower().endswith('.pdf'):
            print(f"Skipping non-PDF file: {file_name}")
            return

        print(f"Processing file: {file_name} from bucket: {bucket_name}")

        source_bucket = storage_client.bucket(bucket_name)
        source_blob = source_bucket.blob(file_name)

        # 1. Download the PDF
        try:
            pdf_content = source_blob.download_as_bytes()
            print(f"Downloaded {file_name}")
        except Exception as e:
            print(f"Error downloading {file_name}: {e}")
            return

        # 2. Extract text from PDF
        text_content = ""
        try:
            # PyPDF2 expects a file-like object
            pdf_reader = PyPDF2.PdfReader(io.BytesIO(pdf_content))
            for page_num in range(len(pdf_reader.pages)):
                page = pdf_reader.pages[page_num]
                text_content += page.extract_text() + "\n"
            print(f"Extracted text from {file_name}")
        except Exception as e:
            print(f"Error extracting text from PDF {file_name}: {e}")
            return

        if not text_content.strip():
            print(f"No text extracted from {file_name}. Skipping summarization.")
            return

        # 3. Call Vertex AI Gemini API for summarization
        try:
            model = genai.GenerativeModel('gemini-2.5-pro')
            prompt = f"Summarize the following document content:\n\n{text_content}\n\nSummary:"
            summary = generate_full_summary(model, prompt, max_output_tokens=2048, max_continuations=5)
            if not summary.strip():
                print("Gemini AI returned an empty summary for the file. Skipping upload.")
                return
            print(f"Generated full summary for {file_name}")
        except Exception as e:
            print(f"Error calling Vertex AI Gemini API for {file_name}: {e}")
            return

        if not summary.strip():
            print(f"Gemini AI returned an empty summary for {file_name}. Skipping upload.")
            return

        # 4. Upload the summary to the destination bucket
        destination_bucket_name = "pdf-summaries-mm-owners" # Your destination bucket
        summary_file_name = f"{os.path.splitext(file_name)[0]}_summary.txt"

        destination_bucket = storage_client.bucket(destination_bucket_name)
        destination_blob = destination_bucket.blob(summary_file_name)

        try:
            destination_blob.upload_from_string(summary, content_type="text/plain")
            print(f"Uploaded summary for {file_name} to {destination_bucket_name}/{summary_file_name}")
        except Exception as e:
            print(f"Error uploading summary for {file_name}: {e}")
            return

        print(f"Successfully processed {file_name}")

    except Exception as e:
        print(f"Error decoding or processing event data: {e}")


def generate_full_summary(model, prompt, max_output_tokens=2048, max_continuations=5):
    summary = ""
    continuation_prompt = prompt
    for i in range(max_continuations):
        try:
            response = model.generate_content(
                continuation_prompt,
                generation_config=genai.types.GenerationConfig(
                    temperature=0.7,
                    max_output_tokens=max_output_tokens
                )
            )
            chunk = response.text.strip() if response.text else ""
            if not chunk:
                print("Model returned empty output. Exiting gracefully.")
                break
        except Exception as e:
            print(f"Error during content generation: {e}")
            break

        summary += chunk

        # Check if output is likely truncated (ends mid-sentence or at token limit)
        # You can use a more sophisticated check if needed
        if len(chunk.split()) < max_output_tokens * 0.9:  # Not close to token limit
            break  # Output is likely complete

        # Prepare prompt to continue summary
        continuation_prompt = f"Continue summarizing the document. Previous summary:\n{summary}\n\nContinuation:"

    return summary
