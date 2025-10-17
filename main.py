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
if not PROJECT_ID:
    # Fallback to environment variable if metadata service is not available
    PROJECT_ID = os.environ.get('GCP_PROJECT') or os.environ.get('GOOGLE_CLOUD_PROJECT')
    if PROJECT_ID:
        print(f"Using PROJECT_ID from environment: {PROJECT_ID}")
    else:
        print("Warning: PROJECT_ID could not be determined from metadata or environment variables")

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

        # Skip processing if file is too large (optional safety check)
        try:
            source_bucket = storage_client.bucket(bucket_name)
            source_blob = source_bucket.blob(file_name)
            
            # Get file size
            source_blob.reload()
            file_size_mb = source_blob.size / (1024 * 1024)
            
            if file_size_mb > 50:  # Skip files larger than 50MB
                print(f"Skipping large file: {file_name} ({file_size_mb:.2f} MB)")
                return
                
            print(f"Processing file: {file_name} from bucket: {bucket_name} ({file_size_mb:.2f} MB)")
            
        except Exception as e:
            print(f"Error getting file info for {file_name}: {e}")
            # Continue processing even if we can't get file size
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
                page_text = page.extract_text()
                if page_text:  # Only add if text was extracted
                    text_content += page_text + "\n"
            print(f"Extracted text from {file_name}: {len(text_content)} characters")
        except Exception as e:
            print(f"Error extracting text from PDF {file_name}: {e}")
            return

        if not text_content.strip():
            print(f"No text extracted from {file_name}. Skipping summarization.")
            return

        # 3. Call Gemini API for summarization
        try:
            model = genai.GenerativeModel('gemini-2.5-pro')  # Using available model
            prompt = (
                "Summarize the following document content by extracting and organizing the details into CSV sections as follows:\n"
                "1. General Information: Reference (e.g., property address or document type), Immediate Due Amount, Total Amount, Due Date\n"
                "2. Ongoing/Recurring Costs: Description, Amount, Frequency\n"
                "3. One-Time Costs: Description, Amount\n"
                "Please output the summary as CSV data, with each section clearly labeled and with appropriate headers. "
                "If a field is not available, leave it blank. Only output the CSV data, nothing else.\n\n"
                f"{text_content[:8000]}\n"  # Limit text content to avoid token limits
                "CSV Summary:"
            )

            print(f"Calling Gemini API for summarization of {file_name}...")
            summary = generate_full_summary(model, prompt, max_output_tokens=4096, max_continuations=5)
            if not summary.strip():
                print("Gemini AI returned an empty summary for the file. Skipping upload.")
                return
            print(f"Generated full summary for {file_name}: {len(summary)} characters")
        except Exception as e:
            print(f"Error calling Gemini API for {file_name}: {e}")
            import traceback
            traceback.print_exc()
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
            print(f"Generating content iteration {i+1}/{max_continuations}...")
            response = model.generate_content(
                continuation_prompt,
                generation_config=genai.types.GenerationConfig(
                    temperature=0.7,
                    max_output_tokens=max_output_tokens
                )
            )
            
            # Check if response has content
            if not response or not hasattr(response, 'text') or not response.text:
                print("Model returned empty response. Exiting gracefully.")
                break
                
            chunk = response.text.strip()
            if not chunk:
                print("Model returned empty text content. Exiting gracefully.")
                break
                
        except Exception as e:
            print(f"Error during content generation iteration {i+1}: {e}")
            import traceback
            traceback.print_exc()
            break

        summary += chunk

        # Check if output is likely truncated (ends mid-sentence or at token limit)
        if len(chunk.split()) < max_output_tokens * 0.75:  # Not close to token limit
            print(f"Content generation complete after {i+1} iterations")
            break  # Output is likely complete

        # Prepare prompt to continue summary (only if we need more iterations)
        if i < max_continuations - 1:
            continuation_prompt = f"Continue summarizing the document. Previous summary:\n{summary[:2000]}\n\nContinuation:"

    return summary
