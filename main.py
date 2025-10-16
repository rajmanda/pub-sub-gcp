import os
import json
from google.cloud import storage, pubsub_v1, aiplatform
from PyPDF2 import PdfReader

# Initialize GCS client
storage_client = storage.Client()

def process_pdf(event, context):
    """Triggered by a message on a Pub/Sub topic."""
    # Parse Pub/Sub message
    pubsub_message = json.loads(event['data'])
    bucket_name = pubsub_message['bucket']
    file_name = pubsub_message['name']

    # Download the PDF from GCS
    source_bucket = storage_client.bucket(bucket_name)
    blob = source_bucket.blob(file_name)
    local_pdf_path = f"/tmp/{file_name}"
    blob.download_to_filename(local_pdf_path)

    # Extract text from the PDF
    extracted_text = extract_text_from_pdf(local_pdf_path)

    # Call Vertex AI for summarization
    summary = call_vertex_ai_for_summary(extracted_text)

    # Upload the summary to the destination bucket
    destination_bucket_name = "pdf-summaries-mm-owners"
    upload_summary_to_gcs(destination_bucket_name, file_name, summary)

def extract_text_from_pdf(pdf_path):
    """Extract text from a PDF file."""
    reader = PdfReader(pdf_path)
    text = ""
    for page in reader.pages:
        text += page.extract_text()
    return text

def call_vertex_ai_for_summary(text):
    """Call Vertex AI to summarize the text."""
    aiplatform.init(project="mm-owners-5b8611", location="us-central1")
    endpoint = aiplatform.Endpoint(endpoint_name="YOUR_VERTEX_AI_ENDPOINT")
    response = endpoint.predict(instances=[{"content": text}])
    return response.predictions[0]['summary']

def upload_summary_to_gcs(bucket_name, original_file_name, summary):
    """Upload the summary to the destination GCS bucket."""
    destination_bucket = storage_client.bucket(bucket_name)
    summary_blob = destination_bucket.blob(f"{original_file_name}.summary.txt")
    summary_blob.upload_from_string(summary)
