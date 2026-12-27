import { nextParisQuarterHour } from './bookingSchedule';

describe('nextParisQuarterHour', () => {
  it('uses the Paris timezone and advances to the next quarter hour', () => {
    expect(nextParisQuarterHour(new Date('2026-12-27T17:38:00Z'))).toEqual({
      date: '2026-12-27',
      time: '18:45',
    });
  });

  it('advances to the next Paris calendar day', () => {
    expect(nextParisQuarterHour(new Date('2026-07-01T21:50:00Z'))).toEqual({
      date: '2026-07-02',
      time: '00:00',
    });
  });
});
