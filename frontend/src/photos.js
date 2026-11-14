// Photographs for the welcome wall and the framed picture on the bookshelf (all public domain in the US; see
// docs/PHOTO_CREDITS.md). `place` positions each print on the welcome wall (CSS offsets); `r` is its tilt in degrees.
export const PHOTOS = [
  { src: '/photos/patent-office-1904.jpg', caption: 'Patent clerk, Bern, 1904', place: 'left:3%;top:4%', r: -6 },
  { src: '/photos/with-mileva-1912.jpg', caption: 'With Mileva, 1912', place: 'left:4%;top:38%', r: 4 },
  { src: '/photos/with-lorentz-1921.jpg', caption: 'With Lorentz, 1921', place: 'left:2%;bottom:3%', r: -3 },
  { src: '/photos/new-york-1921.jpg', caption: 'With Elsa, 1921', place: 'left:40%;top:2%', r: 2 },
  { src: '/photos/with-tagore-1930.jpg', caption: 'With Tagore, 1930', place: 'right:3%;top:4%', r: 5 },
  { src: '/photos/berlin-study.jpg', caption: 'In his Berlin study', place: 'right:4%;top:38%', r: -4 },
  { src: '/photos/with-chaplin-1931.jpg', caption: 'With Chaplin, 1931', place: 'right:2%;bottom:3%', r: 3 },
  { src: '/photos/citizenship-1940.jpg', caption: 'U.S. citizen, 1940', place: 'left:42%;bottom:2%', r: -2 },
  // shelf frame only
  { src: '/photos/vienna-1921.jpg', caption: 'Lecturing in Vienna, 1921' },
  { src: '/photos/nobel-1921.jpg', caption: 'Nobel portrait, 1921' },
  { src: '/photos/pasadena-1931.jpg', caption: 'Blackboard, Pasadena, 1931' },
  { src: '/photos/speaking-1940.jpg', caption: 'At the podium, c. 1940' },
  { src: '/photos/nbc-1950.jpg', caption: 'Against the H-bomb, NBC, 1950' },
]

// "left:3%;top:4%" -> { left: '3%', top: '4%' }
export const placement = (place) => Object.fromEntries(place.split(';').map((kv) => kv.split(':')))
