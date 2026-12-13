-- Query 1: plain group-by with WHERE.
select cust, prod, avg(quant) as avg_quant, max(quant) as max_quant
from sales
where year = 2016
group by cust, prod
order by cust, prod;
