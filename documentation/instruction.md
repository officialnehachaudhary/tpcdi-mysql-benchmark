# TPC-DI, the Data Integration Support Benchmark, which models a typical ETL process that loads a data warehouse. 

source: https://www.tpc.org/tpcdi/ 

## TPC-DI is a benchmark for Data Integration 
Historically, the process of synchronizing a decision support system with data from operational systems has been referred to as Extract, Transform, Load (ETL), and the tools supporting such a process have been referred to as ETL tools. Recently, ETL was replaced by a more comprehensive acronym, data integration (DI). DI describes the process of extracting and combining data from a variety of data source formats, transforming that data into a unified data model representation, and loading it into a data store. The TPC-DI benchmark combines and transforms data extracted from an On-Line Transaction Processing (OTLP) system along with other sources of data and loads it into a data warehouse. The source and destination data models, data transformations, and implementation rules have been designed to be broadly representative of modern data integration requirements. 
 
## our tool: MySQL 
TPC-DI benchmark could be implemented on SQL Server Integration Services, Pentaho Data Integration, Talend Data Studio, SQL scripts, etc., which then load the data warehouse on a DBMS such as SQL Server, Oracle, PostgreSQL, etc. 

## Deliverables: 
- A report in pdf explaining the essential aspects of your implementation, and 
- A zip file containing the code of your implementation, with all necessary instructions to be able to replicate your implementation by the lecturer in standard computing infrastructure. 