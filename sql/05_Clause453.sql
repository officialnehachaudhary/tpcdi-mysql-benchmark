--Clause 4.5.3

DROP TABLE IF EXISTS tpcdi_stage.stg_fw_cmp;

CREATE TABLE tpcdi_stage.stg_fw_cmp (
    PTS DATETIME NOT NULL, CompanyName VARCHAR(60), CIK VARCHAR(10),
    Status VARCHAR(4), IndustryID VARCHAR(2), SPrating VARCHAR(4),
    FoundingDate VARCHAR(8), AddrLine1 VARCHAR(80), AddrLine2 VARCHAR(80),
    PostalCode VARCHAR(12), City VARCHAR(25), StateProvince VARCHAR(20),
    Country VARCHAR(24), CEOname VARCHAR(46), Description VARCHAR(150),
    KEY (CIK, PTS)
);

/*
Load the data from FINWIRE______ Files

cat > ~/load_cmp.sh <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1"
TMP=/tmp/stg_fw_cmp.tsv
MY="mysql --local-infile=1 -h 127.0.0.1 -P 3306 -u root tpcdi"
cd "$DIR"
for f in $(ls | grep -E '^FINWIRE[0-9]{4}Q[1-4]$' | sort); do
  echo "Loading $f"
  LC_ALL=C awk '
    function t(s){ gsub(/^ +| +$/,"",s); return s }
    { sub(/\r$/,"") }
    substr($0,16,3)=="CMP" {
      printf "%s", substr($0,1,15)
      n=split("19 60 79 10 89 4 93 2 95 4 99 8 107 80 187 80 267 12 279 25 304 20 324 24 348 46 394 150", p, " ")
      for(i=1;i<=n;i+=2) printf "\t%s", t(substr($0,p[i],p[i+1]))
      printf "\n"
    }' "$f" > "$TMP"
  $MY -e "
    LOAD DATA LOCAL INFILE '$TMP' INTO TABLE tpcdi_stage.stg_fw_cmp
    CHARACTER SET latin1
    FIELDS TERMINATED BY '\t' ESCAPED BY ''
    LINES TERMINATED BY '\n'
    (@pts,@c1,@c2,@c3,@c4,@c5,@c6,@c7,@c8,@c9,@c10,@c11,@c12,@c13,@c14)
    SET PTS=STR_TO_DATE(@pts,'%Y%m%d-%H%i%s'),
        CompanyName=NULLIF(@c1,''), CIK=NULLIF(@c2,''), Status=NULLIF(@c3,''),
        IndustryID=NULLIF(@c4,''), SPrating=NULLIF(@c5,''), FoundingDate=NULLIF(@c6,''),
        AddrLine1=NULLIF(@c7,''), AddrLine2=NULLIF(@c8,''), PostalCode=NULLIF(@c9,''),
        City=NULLIF(@c10,''), StateProvince=NULLIF(@c11,''), Country=NULLIF(@c12,''),
        CEOname=NULLIF(@c13,''), Description=NULLIF(@c14,'');"
done
rm -f "$TMP"
$MY -e "SELECT COUNT(*) AS total_rows FROM tpcdi_stage.stg_fw_cmp;"
EOF
chmod +x ~/load_cmp.sh

*/


-- ============ 1. Transform + load DimCompany (Historical Load, BatchID = 1) ============

ALTER TABLE tpcdi_stage.stg_fw_cmp 
ADD COLUMN seq BIGINT NOT NULL AUTO_INCREMENT, ADD PRIMARY KEY (seq);

INSERT INTO tpcdi.DimCompany
(SK_CompanyID, CompanyID, Status, Name, Industry, SPrating, isLowGrade,
 CEO, AddressLine1, AddressLine2, PostalCode, City, StateProv, Country,
 Description, FoundingDate, IsCurrent, BatchID, EffectiveDate, EndDate)
WITH
-- One record per company per day: the last posting wins (timestamp, then file order).
daily AS (
  SELECT c.*,
         ROW_NUMBER() OVER (PARTITION BY c.CIK, DATE(c.PTS)
                            ORDER BY c.PTS DESC, c.seq DESC) AS rn
  FROM tpcdi_stage.stg_fw_cmp c
),
-- Resolve lookups, validate rating (invalid -> NULL), convert dates.
resolved AS (
  SELECT d.CIK,
         DATE(d.PTS)                                   AS EffDate,
         d.CompanyName,
         st.ST_NAME                                    AS StatusName,
         ind.IN_NAME                                   AS IndustryName,
         CASE WHEN d.SPrating IN ('AAA','AA','A','BBB','BB','B','CCC','CC','C','D',
                                  'AA+','A+','BBB+','BB+','B+','CCC+',
                                  'AA-','A-','BBB-','BB-','B-','CCC-')
              THEN d.SPrating END                      AS SPrating,
         d.CEOname, d.AddrLine1, d.AddrLine2, d.PostalCode, d.City,
         d.StateProvince, d.Country, d.Description,
         STR_TO_DATE(d.FoundingDate,'%Y%m%d')          AS FoundingDate
  FROM daily d
  LEFT JOIN StatusType st  ON st.ST_ID  = d.Status
  LEFT JOIN Industry   ind ON ind.IN_ID = d.IndustryID
  WHERE d.rn = 1
),
-- Content hash; every field coalesced so (a,NULL) and (NULL,a) differ.
hashed AS (
  SELECT r.*,
         MD5(CONCAT_WS(CHAR(31),
             COALESCE(CompanyName,CHAR(30)), COALESCE(StatusName,CHAR(30)),
             COALESCE(IndustryName,CHAR(30)), COALESCE(SPrating,CHAR(30)),
             COALESCE(CEOname,CHAR(30)), COALESCE(AddrLine1,CHAR(30)),
             COALESCE(AddrLine2,CHAR(30)), COALESCE(PostalCode,CHAR(30)),
             COALESCE(City,CHAR(30)), COALESCE(StateProvince,CHAR(30)),
             COALESCE(Country,CHAR(30)), COALESCE(Description,CHAR(30)),
             COALESCE(CAST(FoundingDate AS CHAR),CHAR(30)))) AS h
  FROM resolved r
),
-- Drop a record whose content repeats the previous one for that company.
changed AS (
  SELECT * FROM (
    SELECT h.*, LAG(h.h) OVER (PARTITION BY h.CIK ORDER BY h.EffDate) AS prev_h
    FROM hashed h) x
  WHERE x.prev_h IS NULL OR x.h <> x.prev_h
),
-- Each row runs until the next row for that company begins.
dated AS (
  SELECT c.*, LEAD(c.EffDate) OVER (PARTITION BY c.CIK ORDER BY c.EffDate) AS NextDate
  FROM changed c
)
SELECT (SELECT COALESCE(MAX(SK_CompanyID),0) FROM DimCompany)
         + ROW_NUMBER() OVER (ORDER BY CAST(CIK AS UNSIGNED), EffDate),
       CAST(CIK AS UNSIGNED),
       StatusName,
       NULLIF(TRIM(CompanyName),''),
       IndustryName,
       SPrating,
       CASE WHEN SPrating IS NULL THEN NULL
            WHEN SPrating LIKE 'A%' OR SPrating LIKE 'BBB%' THEN 0 ELSE 1 END,
       NULLIF(TRIM(CEOname),''),
       NULLIF(TRIM(AddrLine1),''), NULLIF(TRIM(AddrLine2),''),
       NULLIF(TRIM(PostalCode),''), NULLIF(TRIM(City),''),
       NULLIF(TRIM(StateProvince),''), NULLIF(TRIM(Country),''),
       NULLIF(TRIM(Description),''),
       FoundingDate,
       CASE WHEN NextDate IS NULL THEN 1 ELSE 0 END,
       1,
       EffDate,
       COALESCE(NextDate,'9999-12-31')
FROM dated;

-- ============ 2. Alerts for invalid S&P ratings ============
INSERT INTO tpcdi.DImessages
(MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData)
SELECT CURRENT_TIMESTAMP(3), 1, 'DimCompany', 'Invalid SPRating', 'Alert',
       CONCAT('CO_ID = ', CAST(c.CIK AS UNSIGNED),
              ', CO_SP_RATE = ', COALESCE(c.SPrating,''))
FROM tpcdi_stage.stg_fw_cmp c
WHERE c.SPrating IS NULL
   OR c.SPrating NOT IN ('AAA','AA','A','BBB','BB','B','CCC','CC','C','D',
                         'AA+','A+','BBB+','BB+','B+','CCC+',
                         'AA-','A-','BBB-','BB-','B-','CCC-');