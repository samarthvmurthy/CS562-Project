-- Query 4: handout example (count in NY, sum in NJ, max in CT per customer).
select g.cust,
       coalesce(ny.cnt, 0) as count_1_quant,
       nj.total as sum_2_quant,
       ct.biggest as max_3_quant
from (select distinct cust from sales) g
left join (select cust, count(quant) as cnt from sales where state = 'NY' group by cust) ny on ny.cust = g.cust
left join (select cust, sum(quant) as total from sales where state = 'NJ' group by cust) nj on nj.cust = g.cust
left join (select cust, max(quant) as biggest from sales where state = 'CT' group by cust) ct on ct.cust = g.cust
order by g.cust;
