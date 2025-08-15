import requests
import sys
import time
import json
from datetime import datetime

class BackendTester:
    def __init__(self, base_url="https://e4e02284-1874-4395-9045-450627a0a8e7.preview.emergentagent.com"):
        self.base_url = base_url
        self.api_url = f"{base_url}/api"
        self.tests_run = 0
        self.tests_passed = 0
        self.job_id = None

    def log_test(self, name, success, details=""):
        """Log test results"""
        self.tests_run += 1
        if success:
            self.tests_passed += 1
            print(f"✅ {name} - PASSED {details}")
        else:
            print(f"❌ {name} - FAILED {details}")
        return success

    def test_health_check(self):
        """Test GET /api/ endpoint"""
        try:
            response = requests.get(f"{self.api_url}/", timeout=10)
            expected = {"message": "Backend OK"}
            success = response.status_code == 200 and response.json() == expected
            return self.log_test("Health Check", success, f"Status: {response.status_code}, Response: {response.json()}")
        except Exception as e:
            return self.log_test("Health Check", False, f"Error: {str(e)}")

    def test_start_scrape(self):
        """Test POST /api/scrape/start endpoint with exact parameters from review request"""
        try:
            payload = {
                "from_date": "2025-04-22",
                "to_date": "2025-05-03",
                "run_all": False,
                "size": 50,
                "max_pages": 1,
                "batch_size": 500,
                "endorser_only": True
            }
            response = requests.post(f"{self.api_url}/scrape/start", json=payload, timeout=10)
            success = response.status_code == 200
            if success:
                data = response.json()
                self.job_id = data.get("id")
                success = self.job_id is not None and data.get("status") == "queued"
            return self.log_test("Start Scrape", success, f"Status: {response.status_code}, Job ID: {self.job_id}")
        except Exception as e:
            return self.log_test("Start Scrape", False, f"Error: {str(e)}")

    def test_list_jobs(self):
        """Test GET /api/scrape/jobs endpoint"""
        try:
            response = requests.get(f"{self.api_url}/scrape/jobs", timeout=10)
            success = response.status_code == 200
            if success:
                jobs = response.json()
                success = isinstance(jobs, list)
                if self.job_id and jobs:
                    # Check if our job is in the list
                    job_found = any(job.get("id") == self.job_id for job in jobs)
                    success = success and job_found
            return self.log_test("List Jobs", success, f"Status: {response.status_code}, Jobs count: {len(response.json()) if success else 0}")
        except Exception as e:
            return self.log_test("List Jobs", False, f"Error: {str(e)}")

    def test_get_job(self):
        """Test GET /api/scrape/job/{id} endpoint"""
        if not self.job_id:
            return self.log_test("Get Job", False, "No job ID available")
        
        try:
            response = requests.get(f"{self.api_url}/scrape/job/{self.job_id}", timeout=10)
            success = response.status_code == 200
            if success:
                job = response.json()
                success = job.get("id") == self.job_id
            return self.log_test("Get Job", success, f"Status: {response.status_code}, Job status: {job.get('status') if success else 'N/A'}")
        except Exception as e:
            return self.log_test("Get Job", False, f"Error: {str(e)}")

    def wait_for_job_completion(self, timeout=60):
        """Wait for job to complete and test polling - checking processed_papers and percent_complete"""
        if not self.job_id:
            return self.log_test("Job Completion Wait", False, "No job ID available")
        
        print(f"⏳ Polling job {self.job_id} every 5s for up to {timeout}s...")
        start_time = time.time()
        
        while time.time() - start_time < timeout:
            try:
                response = requests.get(f"{self.api_url}/scrape/job/{self.job_id}", timeout=10)
                if response.status_code == 200:
                    job = response.json()
                    status = job.get("status")
                    processed_papers = job.get("processed_papers", 0)
                    percent_complete = job.get("percent_complete", 0)
                    endorsers_found = job.get("endorsers_found", 0)
                    
                    print(f"   Status: {status}, Processed: {processed_papers}, Progress: {percent_complete}%, Endorsers: {endorsers_found}")
                    
                    if status == "done":
                        success = processed_papers > 0 and percent_complete > 0
                        return self.log_test("Job Completion Wait", success, f"Completed in {int(time.time() - start_time)}s, Progress: {percent_complete}%")
                    elif status == "error":
                        return self.log_test("Job Completion Wait", False, f"Job failed: {job.get('error', 'Unknown error')}")
                
                time.sleep(5)
            except Exception as e:
                print(f"   Error checking job status: {str(e)}")
                time.sleep(5)
        
        return self.log_test("Job Completion Wait", False, f"Timeout after {timeout}s")

    def test_get_people(self):
        """Test GET /api/scrape/people/{job_id} endpoint"""
        if not self.job_id:
            return self.log_test("Get People", False, "No job ID available")
        
        try:
            response = requests.get(f"{self.api_url}/scrape/people/{self.job_id}?limit=50", timeout=10)
            success = response.status_code == 200
            if success:
                people = response.json()
                success = isinstance(people, list)
            return self.log_test("Get People", success, f"Status: {response.status_code}, People count: {len(people) if success else 0}")
        except Exception as e:
            return self.log_test("Get People", False, f"Error: {str(e)}")

    def test_get_batches(self):
        """Test GET /api/scrape/batches/{job_id} endpoint"""
        if not self.job_id:
            return self.log_test("Get Batches", False, "No job ID available")
        
        try:
            response = requests.get(f"{self.api_url}/scrape/batches/{self.job_id}", timeout=10)
            success = response.status_code == 200
            if success:
                batches = response.json()
                success = isinstance(batches, dict) and "count" in batches and "batch_size" in batches
                print(f"   Batches info: {batches}")
            return self.log_test("Get Batches", success, f"Status: {response.status_code}")
        except Exception as e:
            return self.log_test("Get Batches", False, f"Error: {str(e)}")

    def test_export_csv(self):
        """Test GET /api/scrape/export/{job_id} endpoint with exact CSV header check"""
        if not self.job_id:
            return self.log_test("Export CSV", False, "No job ID available")
        
        try:
            response = requests.get(f"{self.api_url}/scrape/export/{self.job_id}?offset=0&limit=500", timeout=10)
            success = response.status_code == 200
            if success:
                # Check if response is CSV format
                content_type = response.headers.get('content-type', '')
                csv_content = response.text
                lines = csv_content.strip().split('\n')
                expected_header = "name,email,paper_title,paper_id,paper_abs_url,email_draft"
                header_correct = len(lines) > 0 and lines[0].strip() == expected_header
                success = 'text/csv' in content_type and header_correct
                
                print(f"   CSV Header: {lines[0] if lines else 'No content'}")
                print(f"   Expected: {expected_header}")
                print(f"   Header Match: {header_correct}")
                if len(lines) > 1:
                    print(f"   First 2 data lines:")
                    for i in range(1, min(3, len(lines))):
                        print(f"     {lines[i]}")
                
            return self.log_test("Export CSV", success, f"Status: {response.status_code}, Content-Type: {response.headers.get('content-type', 'N/A')}")
        except Exception as e:
            return self.log_test("Export CSV", False, f"Error: {str(e)}")

    def run_all_tests(self):
        """Run all backend tests"""
        print("🚀 Starting Backend API Tests")
        print(f"Base URL: {self.base_url}")
        print("=" * 50)
        
        # Basic tests
        self.test_health_check()
        self.test_start_scrape()
        self.test_list_jobs()
        self.test_get_job()
        
        # Wait for job completion and test dependent endpoints
        if self.job_id:
            job_completed = self.wait_for_job_completion()
            self.test_get_people()
            if job_completed:
                self.test_get_batches()
                self.test_export_csv()
        
        # Print summary
        print("=" * 50)
        print(f"📊 Backend Tests Summary: {self.tests_passed}/{self.tests_run} passed")
        
        if self.tests_passed == self.tests_run:
            print("🎉 All backend tests passed!")
            return True
        else:
            print("⚠️  Some backend tests failed")
            return False

def main():
    tester = BackendTester()
    success = tester.run_all_tests()
    return 0 if success else 1

if __name__ == "__main__":
    sys.exit(main())