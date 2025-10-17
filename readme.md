info:
 gcp project-id: mm-owners-5b8611
 
Step 1: created service account: sa-pub-sub@mm-owners-5b8611.iam.gserviceaccount.com
 
Step 2: Created new buckets 
	1. pdf-source-mm-owners
	2. pdf-summaries-mm-owners

Step 3: Created a pub/sub topic:   
	    - pdf-summarization-mm-owners-trigger
		- this created   pub/sub Subscription : pdf-summarization-mm-owners-trigger-sub


Step 4: Gave the pubsub.publisher rrole to service account using the following command 

		gcloud pubsub topics add-iam-policy-binding pdf-summarization-mm-owners-trigger \
		--member="serviceAccount:sa-pub-sub@mm-owners-5b8611.iam.gserviceaccount.com" \
		--role="roles/pubsub.publisher"
	  
Step 5: created notification to this topic : 

	gsutil notification create -f json -t projects/mm-owners-5b8611/topics/pdf-summarization-mm-owners-trigger -e OBJECT_FINALIZE gs://pdf-source-mm-owners
 

Step 6:  Verified that notification exists using this command 
		
		gcloud storage buckets notifications list gs://pdf-source-mm-owners --project=mm-owners-5b8611 

Step 7:  Moved object to pdf-source-mm-owners/5019 Lake Hamlin Trail.pdf 

Step 8:  Verified that that file subscription is working using this command  

	gcloud pubsub subscriptions pull pdf-summarization-mm-owners-trigger-sub --limit=1 --auto-ack

-----
Now create 	
Create a Cloud Function:
Choose a runtime (Python is popular for this).
Set the trigger to be the Pub/Sub topic you created.
Write the code to:
Download the PDF from GCS.
Extract text (using a library).
Call the Vertex AI API (using the google-cloud-aiplatform client library).
Upload the summary to the destination GCS bucket.
Ensure the Cloud Function's service account has permissions to read from the source bucket, write to the destination bucket, publish to Pub/Sub, and invoke Vertex AI.


-------------

rm -rf venv # Delete the venv
python -m venv venv
pip install -r requirements.txt
pip show google-cloud-aiplatform
python -c "from google.cloud import aiplatform; print(hasattr(aiplatform, 'GenerativeModel'))"