import type { ReactNode } from 'react';
import { Icon } from './components';
import './home.css';

export function rememberReview() {
  if (location.hash === '#review') sessionStorage.setItem('open-review', '1');
}

function AgendaExample() {
  return (
    <figure className="agenda-example">
      <figcaption>Пример из кабинета</figcaption>
      <div className="agenda-sheet">
        <h2>Мои дедлайны</h2>
        <div className="agenda-day">
          <p>Сегодня</p>
          <div className="agenda-entry">
            <div>
              <strong>Лабораторная № 4</strong>
              <span>Методы сортировки</span>
            </div>
            <time>23:59</time>
          </div>
        </div>
        <div className="agenda-day">
          <p>В пятницу</p>
          <div className="agenda-entry">
            <div>
              <strong>Контрольная</strong>
              <span>Дискретная математика</span>
            </div>
            <time>10:00</time>
          </div>
        </div>
        <p className="agenda-source">
          <Icon name="send" size={16} />
          Объявления ИВТ-1-24
        </p>
      </div>
    </figure>
  );
}

export default function Home({ actions, error }: { actions: ReactNode; error: string }) {
  return (
    <main className="home">
      <header className="home-header">
        <div className="brand">
          <Icon name="bookmark" size={27} />
          deadlines
        </div>
        <a href="#how-it-works" onClick={rememberReview}>
          Как это работает <Icon name="down" size={15} />
        </a>
      </header>
      <section className="home-hero" aria-labelledby="home-title">
        <div className="home-intro">
          <h1 id="home-title">
            Дедлайны из <em>учебных чатов</em>
          </h1>
          <p className="home-lead">
            Соберите задания из Telegram в одном списке. У каждого будет срок сдачи и исходное
            объявление.
          </p>
          {error && (
            <p className="home-error" role="alert">
              {error}
            </p>
          )}
          <div className="home-actions">{actions}</div>
        </div>
        <AgendaExample />
      </section>
      <section className="home-guide" aria-labelledby="how-it-works">
        <h2 id="how-it-works" tabIndex={-1}>
          Как это работает
        </h2>
        <ol>
          <li>
            <Icon name="send" />
            <div>
              <h3>Подключите чат</h3>
              <p>Выберите учебный чат в боте. Для сбора заданий боту нужны права администратора.</p>
            </div>
          </li>
          <li>
            <Icon name="shield" />
            <div>
              <h3>Объявление проходит проверку</h3>
              <p>
                Бот выделяет задания и сроки, а администратор чата проверяет их перед публикацией.
              </p>
            </div>
          </li>
          <li>
            <Icon name="calendar" />
            <div>
              <h3>Откройте свой список</h3>
              <p>
                Смотрите, что сдавать дальше, переходите к объявлению и отмечайте готовые работы.
              </p>
            </div>
          </li>
        </ol>
      </section>
    </main>
  );
}
