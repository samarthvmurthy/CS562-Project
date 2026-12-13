-- Query 9: first-quarter 2018 stats and first-week PA sale dates per product.
select g.prod, q.min_q, q.max_q, coalesce(q.cnt, 0), w.first_date, w.last_date, coalesce(w.cnt, 0)
from (select distinct prod from sales) g
left join (select prod, min(quant) as min_q, max(quant) as max_q, count(quant) as cnt
           from sales where date between '2018-01-01' and '2018-03-31' group by prod) q
       on q.prod = g.prod
left join (select prod, min(date) as first_date, max(date) as last_date, count(quant) as cnt
           from sales where state = 'PA' and day <= 7 group by prod) w
       on w.prod = g.prod
where coalesce(q.cnt, 0) >= 50
order by g.prod;
