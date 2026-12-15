/* What each form question means. Several phrasings map to one key ("open to relocation", "willing to relocate",
 * "can you relocate if required" -> relocate). Patterns are matched against the question text, then the input's
 * autocomplete / name / id / placeholder. Order matters only for ties: more specific keys come first. */
(function (AF) {
  "use strict";
  AF.mapping = {
    // autocomplete tokens are the most reliable signal when present
    AUTOCOMPLETE: {
      "given-name": "first_name", "family-name": "last_name", "additional-name": "middle_name", name: "full_name",
      email: "email", tel: "phone", "tel-national": "phone", "street-address": "address", "address-line1": "address",
      "address-level2": "city", "address-level1": "state", "postal-code": "pin", country: "country", "country-name": "country",
      bday: "dob", organization: "current_company", "organization-title": "current_title", url: "portfolio",
    },
    KEYS: [
      // sensitive / never auto-answered
      ["eeo", [/\b(gender|sex|pronoun|race|ethnic|veteran|disabilit|sexual orientation|caste|religion|marital)\b/]],
      ["aadhaar", [/\b(aadhaa?r|pan (card|number)|passport (no|number)|social security|ssn|national id)\b/]],
      ["consent", [/\b(i (agree|accept|consent|acknowledge|certify|confirm|declare|understand)|privacy (policy|notice)|terms (and|&) conditions|terms of (use|service)|gdpr|data protection|declaration|consent to)\b/]],
      ["how_heard", [/how did you (hear|find|learn)|where did you (hear|find|see)|source of (application|referral)|referral source/]],
      ["referrer", [/\b(referr(ed|al) by|referrer|employee referral name|who referred)\b/]],
      ["cover_letter", [/\bcover ?letter\b|why (do you want|are you interested)|motivation|tell us (about yourself|why)|additional information/]],
      ["resume", [/\b(resume|résumé|cv|curriculum vitae)\b/]],
      // salary
      ["current_salary", [/\b(current|present|last|existing|drawn)\b.{0,25}\b(salary|ctc|compensation|pay|package|stipend)\b/, /\bcurrent ctc\b|\bcctc\b/]],
      ["expected_salary", [/\b(expected|desired|expectation|asking|target|requested)\b.{0,25}\b(salary|ctc|compensation|pay|package|stipend|range)\b/, /\bsalary expectations?\b|\bectc\b|\bexpected ctc\b/, /\b(salary|compensation) (requirement|expectation)/]],
      ["salary_negotiable", [/\b(salary|ctc|compensation)\b.{0,20}\bnegotiable\b|\bnegotiable\b/]],
      // names & contact
      ["first_name", [/\bfirst ?name\b|\bgiven ?name\b|\bfname\b|^first$/]],
      ["last_name", [/\blast ?name\b|\bsur ?name\b|\bfamily ?name\b|\blname\b|^last$/]],
      ["middle_name", [/\bmiddle ?name\b/]],
      ["full_name", [/\b(full|legal|your|candidate'?s?|applicant'?s?) ?name\b|^name\b|^name$/]],
      ["email", [/\be-?mail\b/]],
      ["phone", [/\b(phone|mobile|cell|contact number|telephone|whatsapp)\b/]],
      ["linkedin", [/linked ?in/]],
      ["github", [/git ?hub/]],
      ["portfolio", [/\b(portfolio|personal (website|site)|website|blog|other (link|url)|url)\b/]],
      // address
      ["pin", [/\b(pin ?code|postal ?code|zip ?code|post ?code|zip|pincode)\b/]],
      ["address", [/\b(street|address line|address|residential address|mailing address)\b/]],
      ["state", [/\b(state|province|region)\b/]],
      ["country", [/\bcountry\b(?!.{0,30}\b(authori|eligib|legal|sponsor|citizen))/]],
      ["work_mode", [/\b(work ?mode|work arrangement|work (location )?preference|remote.{0,5}hybrid|hybrid.{0,5}(on-?site|office))\b/]],
      ["preferred_location", [/\b(preferred|desired) (work |job |office )?(locations?|cit(y|ies))\b|\blocations? preferences?\b(?!.{0,40}\b(remote|hybrid|on-?site|office)\b)|\bwhich (locations?|city|cities|offices?)\b|\bwhere would you (like|prefer) to work\b/]],
      ["city", [/\b(city|town|current location|location|where are you (based|located)|based in)\b/]],
      ["dob", [/\b(date of birth|birth ?date|dob|birthday)\b/]],
      // work authorisation (never guessed)
      ["sponsorship", [/\bsponsor(ship)?\b|\bvisa\b.{0,40}\b(require|need)|\b(require|need)\b.{0,40}\bvisa\b/]],
      ["authorized", [/\b(legally )?(authori[sz]ed|eligible|permitted|right) to work\b|\bwork (authori[sz]ation|permit|eligibility)\b|\blegally able to work\b/]],
      ["auth_category", [/\bcitizenship\b|\bnationality\b|\bimmigration status\b|\bvisa (status|type)\b/]],
      // availability
      ["notice_period", [/\bnotice period\b|\bnotice\b.{0,20}\b(days|weeks|months)?\b|how soon can you join|\bjoining time\b/]],
      ["available_immediately", [/\b(join|start|available)\b.{0,20}\bimmediate(ly)?\b|\bimmediate (joiner|joining|start)\b/]],
      ["start_date", [/\b(earliest|available|possible|preferred)?\s?(start|joining) date\b|\bwhen can you (start|join)\b|\bavailability date\b/]],
      ["relocate", [/\breloca(te|tion|ting)\b|\bwilling to move\b|\bopen to moving\b/]],
      ["remote_ok", [/\b(work|working) (remotely|from home)\b|\bremote (work|position|role)\b.{0,20}\?|\bwfh\b/]],
      ["onsite_ok", [/\b(work|working) (from|in|at) (the )?office\b|\bon-?site\b.{0,25}(\?|comfortable|willing|okay|ok)|\bin-?office\b/]],
      ["shifts_ok", [/\bshifts?\b|\bnight (work|shift)\b|\brotational\b/]],
      ["travel_ok", [/\btravel\b/]],
      ["background_check", [/\bbackground (check|verification|screening)\b/]],
      ["worked_here_before", [/\b(previously|ever|before)\b.{0,30}\b(worked|employed)\b.{0,30}\b(here|us|this company|with us|for us)\b|\bformer employee\b|\bworked (here|for us|at this company) before\b/]],
      ["job_type", [/\b(employment|job|position|contract) type\b|\bpermanent\b.{0,10}\bcontract\b|\binternship or full/]],
      ["employment_type", [/\bfull[- ]?time\b.{0,15}\bpart[- ]?time\b|\bpart[- ]?time or full/]],
      // professional
      ["relevant_experience", [/\brelevant (work )?experience\b|\bexperience in (this|the) (role|field|domain)\b|\byears of experience (with|in) /]],
      ["total_experience", [/\b(total|overall|years of|work|professional) (work )?experience\b|\bhow many years\b|\bexperience \(?(in )?years\)?\b|\byoe\b/]],
      ["prior_experience", [/\b(do you have|any) (previous|prior|professional|work|relevant)? ?(work )?experience\b|\bhave you worked (before|professionally)\b/]],
      ["experience_type", [/\b(fresher|experienced)\b/]],
      ["employment_status", [/\b(current )?employment status\b|\bare you currently (employed|working)\b/]],
      ["current_title", [/\b(current|present|latest|most recent) (job )?(title|designation|role|position)\b|^designation$|^job title$/]],
      ["current_company", [/\b(current|present|latest|most recent) (company|employer|organi[sz]ation)\b|^employer$|^company( name)?$/]],
      ["graduation_year", [/\b(graduation|passing|completion|grad) (year|date)\b|\byear of (graduation|passing|completion)\b|\bbatch\b/]],
      ["cgpa", [/\b(cgpa|gpa|percentage|aggregate|grade|marks)\b/]],
      ["degree", [/\b(degree|qualification|education level|highest education|course|discipline|major|field of study|specialization)\b/]],
      ["university", [/\b(university|college|institute|institution|school)\b/]],
      ["skills", [/\b(skills?|technolog(y|ies)|tools|frameworks|programming languages?|tech stack)\b/]],
    ],
    YES: ["yes", "y", "true", "i am", "i do", "i will", "i can", "i have", "willing", "available", "open to it", "sure", "authorized", "eligible"],
    NO: ["no", "n", "false", "i am not", "i do not", "i don't", "i won't", "i will not", "i cannot", "not willing", "not available", "not required", "do not require"],
  };
})(self.AF = self.AF || {});
